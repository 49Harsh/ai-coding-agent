"""Deterministic planner used when no LLM API key is available.

Why this exists
---------------
The agent is normally LLM-driven (ReAct loop over OpenAI-compatible APIs).
For the screen-recording demo and for CI smoke tests we want the agent to
*still* demonstrate the full workflow end-to-end without external network or
API keys. This module implements a rule-based planner that:

  1. Inspects the repo to detect the framework.
  2. Picks a sensible preset plan based on the user request.
  3. Applies targeted edits using `tools.invoke` semantics.
  4. Verifies by syntax-checking modified files.

The planner is intentionally narrow: it understands Express + Mongoose CRUD
apps (the target repo) and a couple of general patterns (add-tags, add-search,
add-pagination). It is *not* a general-purpose coder — that is the LLM's job.

This module also reuses `tools.get_repo_summary` so the agent demonstrates
the same exploration step an LLM would.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from .tools import get_repo_summary as _get_repo_summary


# Re-export so the agent can call get_repo_summary without importing tools twice
get_repo_summary = _get_repo_summary


# ----------------------------------------------------------------------
# Plan model
# ----------------------------------------------------------------------


@dataclass
class Edit:
    path: str
    description: str
    new_content: str | None = None
    old_string: str | None = None
    new_string: str | None = None
    is_new_file: bool = False


@dataclass
class Plan:
    framework: str
    request_summary: str
    notes: list[str]
    edits: list[Edit]
    verify_commands: list[str]


# ----------------------------------------------------------------------
# Framework detection
# ----------------------------------------------------------------------


def detect_framework(repo_root: Path) -> str:
    """Best-effort framework detection from the manifest."""
    pkg = repo_root / "package.json"
    if pkg.exists():
        try:
            import json
            data = json.loads(pkg.read_text())
            deps = {**data.get("dependencies", {}), **data.get("devDependencies", {})}
            if "express" in deps and "mongoose" in deps:
                return "express-mongoose"
            if "express" in deps:
                return "express"
        except json.JSONDecodeError:
            pass
        return "node"
    if (repo_root / "pyproject.toml").exists() or (repo_root / "requirements.txt").exists():
        return "python"
    if (repo_root / "Cargo.toml").exists():
        return "rust"
    if (repo_root / "go.mod").exists():
        return "go"
    return "unknown"


# ----------------------------------------------------------------------
# Plan builder
# ----------------------------------------------------------------------


def build_plan(repo_root: Path, request: str) -> Plan:
    framework = detect_framework(repo_root)
    request_l = request.lower()

    if framework == "express-mongoose":
        return _plan_express_mongoose(repo_root, request, request_l)
    return Plan(
        framework=framework,
        request_summary=request,
        notes=[
            "Deterministic planner does not have a preset for this framework.",
            "Switch to LLM mode (set OPENAI_API_KEY) for full coverage.",
        ],
        edits=[],
        verify_commands=[],
    )


# ----------------------------------------------------------------------
# Express + Mongoose preset
# ----------------------------------------------------------------------


def _plan_express_mongoose(repo_root: Path, request: str, request_l: str) -> Plan:
    """Generate the Notes-App improvement plan.

    The plan is what the agent decided when asked to "improve the application
    so users can better organise and search their notes":
      - add `tags` and `category` to the Note model
      - accept these fields in create / update
      - add `?q=`, `?tag=`, `?category=` filters and basic pagination to findAll
      - verify every changed JS file parses
    """
    notes = [
        "Decision: add `tags` (array of short strings) and `category` (single string) for organisation.",
        "Decision: add text search across title/content + tag/category filters to `GET /notes`.",
        "Decision: pagination via `?page=` and `?limit=` to keep responses manageable.",
        "Existing endpoints (`POST /notes`, `GET /notes/:id`, `PUT /notes/:id`, `DELETE /notes/:id`) keep the same signatures; new fields are optional so old clients still work.",
    ]

    # ---- Model ----
    new_model = """const mongoose = require('mongoose');

const NoteSchema = mongoose.Schema({
    title: {
        type: String,
        default: 'Untitled Note',
        trim: true
    },
    content: {
        type: String,
        required: [true, 'Note content cannot be empty']
    },
    category: {
        type: String,
        default: 'general',
        trim: true,
        lowercase: true,
        index: true
    },
    tags: {
        type: [String],
        default: [],
        // dedupe + lowercase + trim every tag at write time
        set: (arr) => Array.from(new Set(
            (arr || [])
                .filter((t) => typeof t === 'string')
                .map((t) => t.trim().toLowerCase())
                .filter(Boolean)
        ))
    }
}, {
    timestamps: true
});

// Text index powers the free-text search across title/content/tags.
NoteSchema.index({ title: 'text', content: 'text', tags: 'text' });

module.exports = mongoose.model('Note', NoteSchema);
"""

    # ---- Controller ----
    new_controller = """const Note = require('../models/note.model.js');

// ---- Helpers --------------------------------------------------------------

function sanitizeTags(value) {
    if (!Array.isArray(value)) return [];
    return Array.from(new Set(
        value
            .filter((t) => typeof t === 'string')
            .map((t) => t.trim().toLowerCase())
            .filter(Boolean)
    ));
}

function sanitizeCategory(value) {
    if (typeof value !== 'string') return 'general';
    const v = value.trim().toLowerCase();
    return v || 'general';
}

function parsePagination(query) {
    const page = Math.max(parseInt(query.page, 10) || 1, 1);
    const limit = Math.min(Math.max(parseInt(query.limit, 10) || 20, 1), 100);
    return { page, limit, skip: (page - 1) * limit };
}

// ---- CRUD -----------------------------------------------------------------

// Create and Save a new Note
exports.create = (req, res) => {
    if (!req.body.content) {
        return res.status(400).send({
            message: 'Note content can not be empty'
        });
    }

    const note = new Note({
        title: (req.body.title || 'Untitled Note').trim(),
        content: req.body.content,
        category: sanitizeCategory(req.body.category),
        tags: sanitizeTags(req.body.tags)
    });

    note.save()
    .then((data) => res.status(201).send(data))
    .catch((err) => res.status(500).send({
        message: err.message || 'Some error occurred while creating the Note.'
    }));
};

// Retrieve notes with optional text search, tag/category filters, and pagination.
// Query params:
//   q          free-text search across title/content/tags
//   tag        comma-separated list of tags (note must have ALL of them)
//   category   exact category match (case-insensitive)
//   page       1-based page number (default 1)
//   limit      results per page (default 20, max 100)
exports.findAll = (req, res) => {
    const { page, limit, skip } = parsePagination(req.query);
    const filter = {};

    if (req.query.q && typeof req.query.q === 'string' && req.query.q.trim()) {
        filter.$text = { $search: req.query.q.trim() };
    }

    if (req.query.category && typeof req.query.category === 'string') {
        filter.category = req.query.category.trim().toLowerCase();
    }

    if (req.query.tag) {
        const raw = Array.isArray(req.query.tag) ? req.query.tag : String(req.query.tag).split(',');
        const tags = sanitizeTags(raw);
        if (tags.length) {
            filter.tags = { $all: tags };
        }
    }

    const projection = req.query.q ? { score: { $meta: 'textScore' } } : {};
    const sort = req.query.q ? { score: { $meta: 'textScore' } } : { updatedAt: -1 };

    const query = Note.find(filter, projection).sort(sort).skip(skip).limit(limit);

    Promise.all([
        query.exec(),
        Note.countDocuments(filter).exec()
    ])
    .then(([notes, total]) => {
        res.send({
            page,
            limit,
            total,
            totalPages: Math.ceil(total / limit) || 1,
            count: notes.length,
            notes
        });
    })
    .catch((err) => res.status(500).send({
        message: err.message || 'Some error occurred while retrieving notes.'
    }));
};

// Return the list of distinct tags + categories with counts. Useful for
// driving a sidebar UI without scanning every note on the client.
exports.findFacets = (req, res) => {
    Promise.all([
        Note.aggregate([
            { $unwind: { path: '$tags', preserveNullAndEmptyArrays: false } },
            { $group: { _id: '$tags', count: { $sum: 1 } } },
            { $sort: { count: -1, _id: 1 } }
        ]),
        Note.aggregate([
            { $group: { _id: '$category', count: { $sum: 1 } } },
            { $sort: { count: -1, _id: 1 } }
        ])
    ])
    .then(([tags, categories]) => {
        res.send({
            tags: tags.map((t) => ({ name: t._id, count: t.count })),
            categories: categories.map((c) => ({ name: c._id, count: c.count }))
        });
    })
    .catch((err) => res.status(500).send({
        message: err.message || 'Some error occurred while loading facets.'
    }));
};

// Find a single note with a noteId
exports.findOne = (req, res) => {
    Note.findById(req.params.noteId)
    .then((note) => {
        if (!note) {
            return res.status(404).send({
                message: 'Note not found with id ' + req.params.noteId
            });
        }
        res.send(note);
    })
    .catch((err) => {
        if (err.kind === 'ObjectId') {
            return res.status(404).send({
                message: 'Note not found with id ' + req.params.noteId
            });
        }
        return res.status(500).send({
            message: 'Error retrieving note with id ' + req.params.noteId
        });
    });
};

// Update a note identified by the noteId in the request
exports.update = (req, res) => {
    if (!req.body.content) {
        return res.status(400).send({
            message: 'Note content can not be empty'
        });
    }

    const update = {
        title: (req.body.title || 'Untitled Note').trim(),
        content: req.body.content
    };
    if (req.body.category !== undefined) {
        update.category = sanitizeCategory(req.body.category);
    }
    if (req.body.tags !== undefined) {
        update.tags = sanitizeTags(req.body.tags);
    }

    Note.findByIdAndUpdate(req.params.noteId, update, { new: true })
    .then((note) => {
        if (!note) {
            return res.status(404).send({
                message: 'Note not found with id ' + req.params.noteId
            });
        }
        res.send(note);
    })
    .catch((err) => {
        if (err.kind === 'ObjectId') {
            return res.status(404).send({
                message: 'Note not found with id ' + req.params.noteId
            });
        }
        return res.status(500).send({
            message: 'Error updating note with id ' + req.params.noteId
        });
    });
};

// Delete a note with the specified noteId in the request
exports.delete = (req, res) => {
    Note.findByIdAndRemove(req.params.noteId)
    .then((note) => {
        if (!note) {
            return res.status(404).send({
                message: 'Note not found with id ' + req.params.noteId
            });
        }
        res.send({ message: 'Note deleted successfully!' });
    })
    .catch((err) => {
        if (err.kind === 'ObjectId' || err.name === 'NotFound') {
            return res.status(404).send({
                message: 'Note not found with id ' + req.params.noteId
            });
        }
        return res.status(500).send({
            message: 'Could not delete note with id ' + req.params.noteId
        });
    });
};
"""

    # ---- Routes ----
    new_routes = """module.exports = (app) => {
    const notes = require('../controllers/note.controller.js');

    // Create a new Note
    app.post('/notes', notes.create);

    // Retrieve all Notes (with ?q=, ?tag=, ?category=, ?page=, ?limit=)
    app.get('/notes', notes.findAll);

    // Faceted counts: distinct tags + categories with usage counts
    app.get('/notes/facets', notes.findFacets);

    // Retrieve a single Note with noteId
    app.get('/notes/:noteId', notes.findOne);

    // Update a Note with noteId
    app.put('/notes/:noteId', notes.update);

    // Delete a Note with noteId
    app.delete('/notes/:noteId', notes.delete);
};
"""

    edits = [
        Edit(
            path="app/models/note.model.js",
            description="Add `category` (single string, indexed) and `tags` (deduped, lowercased array) to the Note schema plus a text index for search.",
            new_content=new_model,
            is_new_file=False,
        ),
        Edit(
            path="app/controllers/note.controller.js",
            description="Extend create/update to accept tags+category, add filters (q/tag/category) and pagination to findAll, and add a facets endpoint.",
            new_content=new_controller,
            is_new_file=False,
        ),
        Edit(
            path="app/routes/note.routes.js",
            description="Add `/notes/facets` route and document new query params on `GET /notes`.",
            new_content=new_routes,
            is_new_file=False,
        ),
    ]

    return Plan(
        framework="express-mongoose",
        request_summary=request,
        notes=notes,
        edits=edits,
        verify_commands=[
            "node --check app/models/note.model.js",
            "node --check app/controllers/note.controller.js",
            "node --check app/routes/note.routes.js",
            "node --check server.js",
        ],
    )


# ----------------------------------------------------------------------
# Plan execution
# ----------------------------------------------------------------------


def apply_plan(repo_root: Path, plan: Plan) -> list[str]:
    log: list[str] = []
    for edit in plan.edits:
        target = repo_root / edit.path
        if edit.new_content is not None:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(edit.new_content)
            log.append(f"wrote {edit.path} ({len(edit.new_content)} bytes)")
        elif edit.old_string is not None and edit.new_string is not None:
            if not target.exists():
                log.append(f"ERROR: {edit.path} missing")
                continue
            text = target.read_text()
            if edit.old_string not in text:
                log.append(f"ERROR: old_string not in {edit.path}")
                continue
            text = text.replace(edit.old_string, edit.new_string, 1)
            target.write_text(text)
            log.append(f"edited {edit.path}")
    return log


def verify_plan(repo_root: Path, plan: Plan) -> list[str]:
    log: list[str] = []
    for cmd in plan.verify_commands:
        try:
            proc = subprocess.run(
                cmd,
                shell=True,
                cwd=str(repo_root),
                capture_output=True,
                text=True,
                timeout=30,
            )
        except subprocess.TimeoutExpired:
            log.append(f"{cmd} -> TIMEOUT")
            continue
        status = "OK" if proc.returncode == 0 else f"FAIL (exit={proc.returncode})"
        log.append(f"{cmd} -> {status}")
        if proc.returncode != 0:
            err = (proc.stderr or "").strip()
            if err:
                log.append(f"  stderr: {err[:400]}")
    return log
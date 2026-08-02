const Note = require('../models/note.model.js');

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

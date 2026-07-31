# AI Coding Agent

A focused Python 3.11+ agent that takes a single high-level product request,
explores an existing codebase, plans a change, edits the relevant files, and
verifies the result — with **zero third-party dependencies** (stdlib only).

---

## Quick Start

### Option 1 — GUI (Recommended)

```bash
python gui.py
```

A dark-themed desktop UI opens. Select your AI provider, enter a project path
and your prompt, then click **Run Agent**.

### Option 2 — CLI

```bash
# With Google Gemini (or any OpenAI-compatible provider)
set GEMINI_API_KEY=your_key_here
set GEMINI_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai
set GEMINI_MODEL=gemini-2.0-flash

python run.py --repo-path ./workspace/notes-app ^
              --request "Improve the application so users can better organise and search their notes."

# Without an API key — uses the built-in deterministic planner
python run.py --repo-path ./workspace/notes-app ^
              --request "Improve the application so users can better organise and search their notes." ^
              --deterministic
```

### Supported LLM Providers

| Provider | Base URL | Notes |
|----------|----------|-------|
| Google Gemini | `https://generativelanguage.googleapis.com/v1beta/openai` | Free tier available |
| OpenRouter | `https://openrouter.ai/api/v1` | Free models: `google/gemma-4-26b-a4b-it:free` |
| Groq | `https://api.groq.com/openai/v1` | Fast inference, free tier |
| OpenAI | `https://api.openai.com/v1` | `gpt-4o-mini` recommended |
| Ollama | `http://localhost:11434/v1` | Fully local |

After a run you will find:

| File | Contents |
|------|----------|
| `output/summary.md` | Human-readable summary of changes |
| `output/report.json` | Machine-readable run report |
| `output/transcript.md` | Full thought / tool-call / result log |
| `output/changed_files.txt` | List of files the agent modified |
| `logs/run-YYYY-MM-DD.jsonl` | JSON event log for replay / audit |

---

## What the Agent Does on the Target Repo

For the request *"Improve the application so users can better organise and
search their notes"*, the agent explores `node-easy-notes-app` and implements:

| File | Change |
|------|--------|
| `app/models/note.model.js` | Add `category` (indexed string) and `tags` (deduped, lowercased array) + MongoDB full-text index across `title`, `content`, `tags` |
| `app/controllers/note.controller.js` | Accept `category` + `tags` in create/update; add `q`, `tag`, `category`, `page`, `limit` query params to `GET /notes`; add `findFacets` controller |
| `app/routes/note.routes.js` | Wire up new `GET /notes/facets` endpoint |

Existing endpoints keep the same signatures; new fields are **optional** so
old clients continue to work unchanged.

### New API Endpoints

```http
GET /notes?q=mongodb&tag=tutorial&category=database&page=1&limit=20
GET /notes/facets
```

`q` runs a MongoDB `$text` search ranked by score. `tag` accepts
comma-separated values (all must match). `category` is case-insensitive exact
match. `page`/`limit` add pagination.

---

## Architecture

```
ai-coding-agent/
├── agent/
│   ├── __init__.py        # public exports
│   ├── agent.py           # ReAct loop + fake-summary detection + transcript
│   ├── config.py          # dataclass config; reads env vars (GEMINI_*)
│   ├── deterministic.py   # rule-based fallback planner (Express + Mongoose)
│   ├── llm.py             # OpenAI-compatible HTTP client (stdlib urllib only)
│   ├── prompts.py         # system prompt — Windows-aware, tool-use enforced
│   └── tools.py           # 7 sandboxed tools + OpenAI function schemas
├── gui.py                 # Tkinter GUI launcher (python gui.py)
├── run.py                 # CLI entry point
├── test_agent.py          # 10 smoke + end-to-end tests
├── workspace/
│   └── notes-app/         # clone of node-easy-notes-app (target)
├── output/                # reports from the most recent run
└── logs/                  # JSONL event log per run-date
```

### Component Responsibilities

**`llm.py`** — Minimal OpenAI-compatible HTTP client using `urllib` only.
Supports automatic exponential-backoff retry on 429 rate-limit errors (up to
60 s wait), and a 2-second inter-request delay to respect free-tier RPM limits.
Works with Gemini, OpenRouter, Groq, OpenAI, Ollama, vLLM, Together, Azure.

**`tools.py`** — Seven sandboxed tools:

| Tool | Purpose |
|------|---------|
| `get_repo_summary` | File tree + manifest + README — cheap first look |
| `list_files` | Directory listing |
| `read_file` | File contents (truncated to max_lines) |
| `grep` | Regex search across files |
| `write_file` | Create / overwrite a file |
| `edit_file` | Targeted old→new string replacement |
| `run_command` | Shell command (Windows CMD, repo root as cwd) |

All path operations are sandboxed: any path that resolves outside the repo
root raises an error before touching the filesystem.

**`agent.py`** — ReAct loop with two safety features:
1. **Step cap** (default 25) prevents runaway loops.
2. **Fake-summary detection** — if the LLM writes a `## Summary` claiming
   files were changed but never called `write_file` / `edit_file`, the agent
   pushes back with a reminder and forces a real tool call. This fixes a
   common failure mode of smaller models.

**`prompts.py`** — System prompt that instructs the model to:
- Use Windows-compatible commands (`dir` not `ls`)
- Call `write_file`/`edit_file` before writing any Summary
- Act directly on simple tasks (≤ 3 steps); explore first for complex ones

**`deterministic.py`** — Rule-based fallback for CI and offline demos.
Detects Express + Mongoose apps and applies a hard-coded preset that adds
tags, categories, full-text search, and pagination — identical to what a
well-prompted LLM would produce. Falls back automatically when the LLM errors
or no API key is configured.

**`config.py`** — Reads `GEMINI_API_KEY`, `GEMINI_BASE_URL`, `GEMINI_MODEL`
from the environment; all fields are overridable per-run via CLI flags or by
passing an `AgentConfig` object directly (used by `gui.py`).

**`gui.py`** — Tkinter GUI. Provider dropdown (OpenRouter/Gemini/Groq),
editable API key and model fields, folder browser, multi-line prompt box,
real-time colour-coded log output. Runs the agent in a background thread so
the UI never freezes. Copies changed files back to the original repo folder
after each run.

---

## Agent Workflow

```
User request
    │
    ▼
get_repo_summary()          ← auto, before first LLM call
    │
    ▼
┌─────────────────────────────────────┐
│           ReAct Loop                │
│                                     │
│  LLM call ──► tool call returned?  │
│     ▲              │ yes            │
│     │         invoke tool           │
│     │         append result         │
│     └─────────────┘                 │
│                                     │
│  stop when LLM emits "## Summary"   │
│  or step cap (25) is hit            │
│                                     │
│  [safety] fake-summary detected?    │
│     → push reminder → continue loop │
└─────────────────┬───────────────────┘
                  │
                  ▼
         diff files vs snapshot
         write output/summary.md
         write output/report.json
         write output/transcript.md
```

---

## Repository Exploration

The agent explores in three layers (cheapest first):

1. **`get_repo_summary`** — file tree (depth 4, skips `.git` / `node_modules`
   / `dist` / `build`) + manifest contents + README excerpt. One call gives
   the LLM ~90% of what it needs.

2. **Targeted tools** — `list_files`, `read_file`, `grep` for anything the
   summary missed (e.g. reading the model file, the controller, the routes).

3. **Framework detection (deterministic path)** — reads `package.json` deps
   to pick a preset plan (`express-mongoose` → notes-app preset).

The agent never shells out for exploration — `ls`, `cat`, `find` are
intentionally unavailable so the agent uses structured tools and stays inside
the path sandbox.

---

## Running the Tests

```bash
python test_agent.py
```

```
PASS  test_resolve_sandbox_blocks_path_escape
PASS  test_list_files_returns_entries
PASS  test_read_file_truncates_long_files
PASS  test_grep_finds_match
PASS  test_write_and_edit_roundtrip
PASS  test_detect_framework_express_mongoose
PASS  test_plan_includes_model_controller_routes
PASS  test_apply_plan_modifies_files
PASS  test_verify_passes_for_express_mongoose_plan
PASS  test_end_to_end_deterministic_run
10/10 tests passed
```

---

## Assumptions and Trade-offs

**Assumptions**

- The target repo has a manifest (`package.json` / `pyproject.toml` / etc.).
  Without one the deterministic planner has no anchor; the LLM path still works.
- The user request is intentionally open-ended. The agent picks a reasonable
  interpretation (tags + categories + full-text search + pagination) and
  documents it in the summary.
- The agent edits a working copy at `workspace/target/` and copies changes
  back to the original. Pass `--in-place` to skip the copy.

**Trade-offs**

| Decision | Reason |
|----------|--------|
| ReAct loop over hard-coded workflow | Generalises to new task types with no code changes |
| `urllib` only, no SDK | Zero install cost; works on any Python 3.11+ env |
| 2-second inter-request delay | Stays within free-tier RPM limits (Groq 30 RPM, Gemini 15 RPM) |
| Fake-summary detection | Fixes smaller models that describe changes in text without calling tools |
| Single tool call per turn | Predictable loop, readable transcripts; slower than batched calls |
| Deterministic fallback | CI-friendly; no API key needed for smoke tests |

---

## Running the Agent on a New Request (Interview Follow-up)

```bash
python run.py --repo-path ./workspace/notes-app ^
              --request "<the new request>"
```

The agent re-explores the (now-modified) repo, decides what to change, edits,
and verifies — same workflow, no code changes needed.

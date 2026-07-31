# AI Coding Agent

A small, focused Python 3.11+ agent that takes a single high-level product
request, explores an existing codebase, plans a change, edits the relevant
files, and verifies the result.

This repo contains the agent itself (`agent/` and `run.py`) plus a working
copy of the [node-easy-notes-app](https://github.com/callicoder/node-easy-notes-app)
under `workspace/target/` after the agent has modified it.

---

## Quick start

```bash
# 1. With an OpenAI-compatible LLM (OpenAI, OpenRouter, Together, Ollama, vLLM, etc.)
export OPENAI_API_KEY=sk-...
export OPENAI_BASE_URL=https://api.openai.com/v1   # default; override for other providers
export OPENAI_MODEL=gpt-4o-mini                     # default; pick any model you have access to
python run.py --repo-path ./workspace/target \
              --request "Improve the application so users can better organise and search their notes."

# 2. Without an API key — uses the built-in deterministic planner (still explores, plans, edits, verifies)
python run.py --repo-path ./workspace/target \
              --request "Improve the application so users can better organise and search their notes." \
              --deterministic
```

The agent by default edits a **working copy** of the repo at
`./workspace/target/` so the original is untouched. Pass `--in-place` to
edit the original directly.

After the run finishes you'll find:
- `output/summary.md` — human-readable summary
- `output/report.json` — machine-readable run report
- `output/transcript.md` — full thought / tool-call / tool-result transcript
- `output/changed_files.txt` — list of files the agent modified or created
- `logs/run-YYYY-MM-DD.jsonl` — one JSON event per line, suitable for replay/audit

---

## What the agent does to the target repo

For the request *"Improve the application so users can better organise and
search their notes"*, the agent decided on the following plan (full transcript
in `output/transcript.md`):

| File | Change |
|------|--------|
| `app/models/note.model.js` | Add `category` (single string, indexed) and `tags` (deduped / lowercased array) to the Note schema, plus a MongoDB text index across `title`, `content`, and `tags`. |
| `app/controllers/note.controller.js` | Accept `category` and `tags` in create/update; add `q`, `tag`, `category`, `page`, `limit` query params to `GET /notes`; add a new `findFacets` controller that returns tag/category usage counts. |
| `app/routes/note.routes.js` | Wire up the new `GET /notes/facets` endpoint. |

Existing endpoints keep the same signatures; new fields are optional so old
clients continue to work unchanged. `node --check` passes on every changed
file.

### New endpoints

```http
GET /notes?q=mongodb&tag=tutorial&category=database&page=1&limit=20
GET /notes/facets
```

`q` runs a `$text` search and ranks results by `textScore`. `tag` accepts a
comma-separated list and matches notes that contain **all** of those tags.
`category` is an exact (case-insensitive) match.

---

## Architecture

```
ai-coding-agent/
├── agent/
│   ├── __init__.py        # public exports
│   ├── agent.py           # ReAct-style loop, transcript rendering, file-diffing
│   ├── config.py          # dataclass config; reads env vars
│   ├── deterministic.py   # rule-based planner used when no LLM is available
│   ├── llm.py             # OpenAI-compatible chat client (stdlib only)
│   ├── prompts.py         # system prompt + first user message
│   └── tools.py           # 7 tools the agent can call + OpenAI tools-schema
├── run.py                 # CLI entry point
├── test_agent.py          # smoke + end-to-end tests
├── README.md              # this file
├── workspace/target/      # working copy of the modified target repo
├── output/                # reports from the most recent run
└── logs/                  # JSONL event log per run
```

### Component responsibilities

- **`llm.py`** — A minimal OpenAI-compatible chat client. Uses `urllib` only
  (no SDK), so the agent has zero install cost beyond the Python standard
  library. Talks to OpenAI, OpenRouter, Together, Ollama (`/v1`), vLLM, Azure
  (with a custom base URL), etc.

- **`tools.py`** — The agent's hands. Seven tools covering exploration
  (`list_files`, `read_file`, `grep`, `get_repo_summary`) and modification
  (`write_file`, `edit_file`, `run_command`). Each tool returns a string
  result that becomes part of the LLM's context window. Tools are sandboxed:
  paths are resolved against the configured repo root and an exception is
  raised if a path tries to escape.

- **`agent.py`** — The ReAct loop. Sends the conversation to the LLM,
  executes any returned tool call, appends the result, and loops. Hard-caps
  the number of steps to prevent runaway loops. Falls back to the
  deterministic planner if the LLM errors out or no API key is configured.

- **`prompts.py`** — A single system prompt that instructs the model to
  explore before editing, plan before executing, make minimal focused
  changes, verify when possible, and be honest about trade-offs.

- **`deterministic.py`** — A rule-based planner that recognises a small
  number of common framework / request combinations and produces a working
  implementation without an LLM. Used when no API key is available, and as a
  safety net when the LLM path errors out. Currently ships presets for
  Express + Mongoose CRUD apps; can be extended with more presets.

- **`config.py`** — A simple dataclass that reads `OPENAI_API_KEY`,
  `OPENAI_BASE_URL`, `OPENAI_MODEL` from the environment and supports
  per-run overrides from the CLI.

### Why ReAct?

ReAct (Reason + Act) is the simplest agent loop that lets the model decide
which tool to call based on what it has learned so far. The trade-off vs.
hard-coded workflows is that ReAct can spend more tokens — but for
single-product-request tasks like this assignment, that overhead is paid
once and the agent ends up much more general than a workflow engine.

---

## Agent workflow

```
        ┌─────────────────────────────────────────────┐
        │              user request                   │
        │ "improve organisation and search for notes" │
        └─────────────────┬───────────────────────────┘
                          │
                          ▼
              ┌───────────────────────┐
              │   get_repo_summary    │  (auto, before first LLM call)
              └───────────┬───────────┘
                          │
                          ▼
        ┌──────────────────────────────────────────┐
        │             ReAct loop                   │
        │  ┌────────────┐   ┌────────────────────┐ │
        │  │   LLM call │ → │ tool call returned?│ │
        │  └────────────┘   └─────────┬──────────┘ │
        │              ▲             │ yes        │
        │              │ append tool │            │
        │              │ result &    │            │
        │              │ loop        ▼            │
        │              │      ┌───────────────┐    │
        │              │      │ invoke tool   │    │
        │              │      └───────┬───────┘    │
        │              │              │            │
        │              └──────────────┘            │
        │                                          │
        │  stop when LLM emits "## Summary"        │
        │  or when step cap (default 25) is hit    │
        └─────────────────┬────────────────────────┘
                          │
                          ▼
                ┌───────────────────────┐
                │ diff files vs snapshot│  → changed_files.txt
                │ write summary.md      │  → output/summary.md
                │ write report.json     │  → output/report.json
                │ write transcript.md   │  → output/transcript.md
                └───────────────────────┘
```

---

## Repository exploration

The agent explores a target repository in three layers, cheapest first:

1. **`get_repo_summary`** — file tree (depth-limited, skipping `.git`,
   `node_modules`, `dist`, `build`), plus the contents of any manifest
   (`package.json`, `pyproject.toml`, `requirements.txt`, `Cargo.toml`,
   `go.mod`, `pom.xml`, `build.gradle`, `Gemfile`) and the README. This
   single call gives the LLM 90% of what it needs to identify the
   framework and the file layout.

2. **Targeted tools** — `list_files`, `read_file`, and `grep` for anything
   the summary didn't cover. The agent is told in the system prompt to
   explore *before* editing, so it usually reads the entrypoint file, the
   data model, and the controller/handler layer first.

3. **Framework detection (deterministic path only)** — inspects the
   manifest to pick a preset plan. Used by the fallback planner and for
   smoke-testing the workflow without an LLM.

The agent never runs `cat`, `find`, or `grep` via the shell — those
operations are exposed as first-class tools so the agent sees structured
results and can stay within the path sandbox.

---

## How a real LLM call looks

The agent speaks the standard OpenAI Chat Completions protocol:

```json
POST /chat/completions
{
  "model": "gpt-4o-mini",
  "messages": [
    {"role": "system", "content": "..."},
    {"role": "user", "content": "Improve the application ..."}
  ],
  "tools": [
    {"type": "function", "function": {"name": "list_files", ...}},
    {"type": "function", "function": {"name": "read_file", ...}},
    ...
  ],
  "tool_choice": "auto"
}
```

The model returns either a free-form text answer (the final summary) or a
single `tool_calls` entry, which the agent invokes, appends the result as a
`tool` message, and loops. This is the same protocol used by the OpenAI
Python SDK, OpenRouter, vLLM, Ollama's `/v1` shim, and most hosted
providers.

---

## Tests

```bash
python test_agent.py
```

10 tests, covering:

- Path sandbox (escapes are refused)
- `list_files`, `read_file` (with truncation), `grep`
- `write_file` + `edit_file` round-trip
- Framework detection
- Plan building
- Plan application
- Plan verification (`node --check` on every modified file)
- End-to-end run against the real target repo in deterministic mode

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

## Assumptions and trade-offs

**Assumptions**

- The target repo's manifest describes a real framework (package.json,
  pyproject.toml, etc.). If the repo has none, the deterministic planner
  has nothing to anchor on — the LLM path still works, but won't get a
  preset hint.
- The user request is open-ended by design. The agent picks a reasonable
  interpretation and documents the choice in its summary, rather than
  asking clarifying questions.
- A working copy of the repo lives at `./workspace/target/`. The agent
  edits the copy, never the original, unless `--in-place` is passed.

**Trade-offs**

- **ReAct loop vs. hard-coded workflow.** ReAct spends more tokens but
  generalises to new task types. A workflow engine is cheaper per task but
  must be re-authored for each new pattern. For this assignment (and the
  follow-up requests during the interview) ReAct is the better fit.
- **Stdlib-only LLM client.** No `openai` / `anthropic` SDK dependency,
  which keeps the install cost to zero and makes the agent portable.
  Trade-off: streaming is not used, which slightly increases wall time.
- **Deterministic planner is narrow.** It currently ships a preset for
  Express + Mongoose CRUD apps. New framework presets are cheap to add
  (~100 lines each), and the LLM path handles everything regardless.
- **No persistent memory.** Each run starts fresh. Adding cross-run
  memory is a small change (a JSON file holding past plans / past
  failures) but is out of scope for this assignment.
- **Single tool call per turn.** The model is told to emit one tool call
  per response. This keeps the loop predictable and the transcripts
  readable, at the cost of being slower than batched tool calls.

---

## How to generalise to a new request

The interview follow-up will give the agent a new product request. To run
it:

```bash
python run.py --repo-path ./workspace/target \
              --request "<the new request>"
```

The agent will re-explore the (now-modified) repo, decide what to change,
edit, and verify — exactly the same workflow, with no code changes needed.
New presets can be added to `deterministic.py` if you want the fallback
planner to handle the request without an LLM.

---

## Repository structure after this run

```
workspace/target/                  ← the modified notes app
├── .agent_manifest.json           ← file-hash snapshot for diffing
├── package.json                   (unchanged)
├── server.js                      (unchanged)
├── Readme.md                      (unchanged)
├── config/database.config.js      (unchanged)
└── app/
    ├── models/note.model.js       (MODIFIED — added tags + category + text index)
    ├── controllers/note.controller.js (MODIFIED — search, filters, pagination, facets)
    └── routes/note.routes.js      (MODIFIED — added /notes/facets)
```
# ai-coding-agent

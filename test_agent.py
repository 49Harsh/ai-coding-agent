"""Smoke tests for the agent.

Run with:
    python -m pytest test_agent.py -q
or just:
    python test_agent.py

These tests exercise the deterministic path end-to-end against the real
target-repo, plus a handful of unit-level checks for the tools.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# Make `agent` importable
sys.path.insert(0, str(Path(__file__).resolve().parent))

from agent.agent import CodingAgent
from agent.config import load_config
from agent.deterministic import apply_plan, build_plan, detect_framework, verify_plan
from agent.tools import _resolve, invoke


REPO = Path(__file__).resolve().parent.parent / "target-repo"


# ----------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------


def _make_workspace() -> Path:
    """Copy the real target repo into a temp working tree."""
    work = Path(tempfile.mkdtemp(prefix="agent-test-"))
    if REPO.exists():
        shutil.copytree(REPO, work / "target")
    return work / "target"


# ----------------------------------------------------------------------
# Tool tests
# ----------------------------------------------------------------------


def test_resolve_sandbox_blocks_path_escape():
    work = _make_workspace()
    try:
        try:
            _resolve(work, "../etc/passwd")
        except RuntimeError:
            return  # success
        raise AssertionError("expected sandbox to block path escape")
    finally:
        shutil.rmtree(work.parent, ignore_errors=True)


def test_list_files_returns_entries():
    work = _make_workspace()
    try:
        out = invoke(work, "list_files", {"path": "."})
        data = json.loads(out)
        assert "entries" in data
        names = {e["name"] for e in data["entries"]}
        assert "package.json" in names
        assert "app" in names
    finally:
        shutil.rmtree(work.parent, ignore_errors=True)


def test_read_file_truncates_long_files():
    work = _make_workspace()
    try:
        full = (work / "package.json").read_text()
        out = invoke(work, "read_file", {"path": "package.json", "max_lines": 3})
        # The truncated output must be shorter than the full file
        assert len(out) < len(full), "truncated output should be shorter than full file"
        # Should include a truncation marker
        assert "truncated" in out.lower() or len(out.splitlines()) <= 5
    finally:
        shutil.rmtree(work.parent, ignore_errors=True)


def test_grep_finds_match():
    work = _make_workspace()
    try:
        out = invoke(work, "grep", {"pattern": "Express", "path": "."})
        assert "Express" in out
    finally:
        shutil.rmtree(work.parent, ignore_errors=True)


def test_write_and_edit_roundtrip():
    work = _make_workspace()
    try:
        invoke(work, "write_file", {"path": "scratch.txt", "content": "alpha beta gamma\n"})
        assert (work / "scratch.txt").read_text() == "alpha beta gamma\n"
        out = invoke(work, "edit_file", {"path": "scratch.txt", "old_string": "beta", "new_string": "BETA"})
        assert "edited" in out
        assert (work / "scratch.txt").read_text() == "alpha BETA gamma\n"
    finally:
        shutil.rmtree(work.parent, ignore_errors=True)


# ----------------------------------------------------------------------
# Deterministic planner tests
# ----------------------------------------------------------------------


def test_detect_framework_express_mongoose():
    work = _make_workspace()
    try:
        assert detect_framework(work) == "express-mongoose"
    finally:
        shutil.rmtree(work.parent, ignore_errors=True)


def test_plan_includes_model_controller_routes():
    work = _make_workspace()
    try:
        plan = build_plan(work, "improve organisation and search")
        paths = {e.path for e in plan.edits}
        assert "app/models/note.model.js" in paths
        assert "app/controllers/note.controller.js" in paths
        assert "app/routes/note.routes.js" in paths
    finally:
        shutil.rmtree(work.parent, ignore_errors=True)


def test_apply_plan_modifies_files():
    work = _make_workspace()
    try:
        plan = build_plan(work, "improve organisation and search")
        log = apply_plan(work, plan)
        assert any("app/models/note.model.js" in line for line in log)
        # Files now contain the new content
        assert "tags" in (work / "app/models/note.model.js").read_text()
        assert "$text" in (work / "app/controllers/note.controller.js").read_text()
    finally:
        shutil.rmtree(work.parent, ignore_errors=True)


def test_verify_passes_for_express_mongoose_plan():
    work = _make_workspace()
    try:
        plan = build_plan(work, "improve organisation and search")
        apply_plan(work, plan)
        log = verify_plan(work, plan)
        assert all("OK" in line for line in log), log
    finally:
        shutil.rmtree(work.parent, ignore_errors=True)


# ----------------------------------------------------------------------
# End-to-end
# ----------------------------------------------------------------------


def test_end_to_end_deterministic_run():
    """Run the full CodingAgent against the real target repo in deterministic mode."""
    work = _make_workspace()
    try:
        CodingAgent.snapshot_repo(work)
        cfg = load_config(
            repo_path=str(work),
            request="Improve the application so users can better organise and search their notes.",
            api_key="",  # force deterministic
            allow_deterministic_fallback=True,
        )
        report = CodingAgent(cfg).run()
        assert report["mode"] == "deterministic"
        assert "app/models/note.model.js" in report["changed_files"]
        assert "app/controllers/note.controller.js" in report["changed_files"]
        assert "app/routes/note.routes.js" in report["changed_files"]
        assert all("OK" in line for line in report["verify_log"])
    finally:
        shutil.rmtree(work.parent, ignore_errors=True)


# ----------------------------------------------------------------------
# Runner
# ----------------------------------------------------------------------


def _run() -> int:
    tests = [v for k, v in globals().items() if k.startswith("test_") and callable(v)]
    failures = []
    for t in tests:
        name = t.__name__
        try:
            t()
            print(f"  PASS  {name}")
        except Exception as e:  # noqa: BLE001
            failures.append((name, e))
            print(f"  FAIL  {name}: {type(e).__name__}: {e}")
    print()
    print(f"{len(tests) - len(failures)}/{len(tests)} tests passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(_run())
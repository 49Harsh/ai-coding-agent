#!/usr/bin/env python3
"""CLI entry point for the AI coding agent (powered by Google Gemini).

Usage
-----
    # With Google Gemini API
    export GEMINI_API_KEY=AQ...
    python run.py --repo-path ./target-repo \\
                  --request "Improve the application so users can better organise and search their notes."

    # Without an API key — uses the deterministic planner
    python run.py --repo-path ./target-repo \
                  --request "Improve the application so users can better organise and search their notes." \
                  --deterministic

By default the agent edits a *copy* of the repo at ./workspace/target so the
original target-repo is left untouched. Pass --in-place to edit the original
folder directly.

Outputs
-------
    logs/run-YYYY-MM-DD.jsonl    one JSON event per line (the full transcript)
    output/summary.md            human-readable summary of what the agent did
    output/changed_files.txt     list of files the agent modified
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import sys
from pathlib import Path

# Allow running as a script: `python run.py ...`
sys.path.insert(0, str(Path(__file__).resolve().parent))

from agent.agent import CodingAgent
from agent.config import load_config


DEFAULT_REQUEST = (
    "Improve the application so users can better organise and search their notes."
)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Run the AI coding agent on a repo.")
    p.add_argument("--repo-path", required=True, help="Path to the repository to modify.")
    p.add_argument("--request", default=DEFAULT_REQUEST, help="Product request for the agent.")
    p.add_argument(
        "--in-place",
        action="store_true",
        help="Edit the original repo directly instead of a working copy.",
    )
    p.add_argument("--model", default=None, help="Override the Gemini model (e.g. gemini-1.5-pro, gemini-2.0-flash).") 
    p.add_argument("--base-url", default=None, help="Override the LLM API base URL.")
    p.add_argument("--api-key", default=None, help="Override the LLM API key.")
    p.add_argument("--max-steps", type=int, default=25, help="Max agent steps before stopping.")
    p.add_argument("--log-dir", default="logs", help="Directory to write JSONL logs to.")
    p.add_argument("--output-dir", default="output", help="Directory to write the summary report to.")
    p.add_argument(
        "--deterministic",
        action="store_true",
        help="Skip the LLM and use the built-in rule-based planner (default if no API key).",
    )
    return p.parse_args()


def main() -> int:
    args = parse_args()

    src = Path(args.repo_path).resolve()
    if not src.exists():
        print(f"ERROR: repo path does not exist: {src}", file=sys.stderr)
        return 1

    workspace = Path(__file__).resolve().parent / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    target = src if args.in_place else workspace / "target"

    if not args.in_place:
        if target.exists():
            # On Windows, .git objects are read-only; use onerror to force-delete.
            import stat
            def _force_remove(func, path, _exc):
                os.chmod(path, stat.S_IWRITE)
                func(path)
            shutil.rmtree(target, onerror=_force_remove)
        # Ignore workspace/logs/output to prevent infinite recursion
        # when --repo-path points to the agent's own directory.
        _ignore = shutil.ignore_patterns(
            "workspace", "logs", "output", ".git", "__pycache__", "*.pyc", ".env"
        )
        shutil.copytree(src, target, ignore=_ignore)

    CodingAgent.snapshot_repo(target)

    overrides: dict = {
        "repo_path": str(target),
        "request": args.request,
        "max_steps": args.max_steps,
        "log_dir": args.log_dir,
        "allow_deterministic_fallback": True,
    }
    if args.model:
        overrides["model"] = args.model
    if args.base_url:
        overrides["base_url"] = args.base_url
    if args.api_key:
        overrides["api_key"] = args.api_key
    if args.deterministic:
        overrides["allow_deterministic_fallback"] = True
    cfg = load_config(**overrides)
    # If user forced deterministic, blank the key so we always take that path
    if args.deterministic:
        cfg.api_key = ""

    agent = CodingAgent(cfg)
    print(f"[run] repo={cfg.repo_path}")
    print(f"[run] request={cfg.request}")
    print(f"[run] llm={'enabled (' + cfg.model + ')' if cfg.api_key else 'disabled — deterministic planner'}")

    report = agent.run()

    # Persist the report
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    (output_dir / "report.json").write_text(json.dumps(report, indent=2, default=str))
    (output_dir / "changed_files.txt").write_text("\n".join(report.get("changed_files", [])))
    (output_dir / "transcript.md").write_text(report.get("transcript", ""))

    summary = _render_summary(report)
    (output_dir / "summary.md").write_text(summary)

    print()
    print(summary)
    print()
    print(f"[done] mode={report['mode']} steps={report['steps']} files_changed={len(report['changed_files'])}")
    print(f"[done] report -> {output_dir}/report.json")
    print(f"[done] summary -> {output_dir}/summary.md")
    return 0


def _render_summary(report: dict) -> str:
    changed = report.get("changed_files", [])
    out = [
        f"# Agent run summary",
        f"",
        f"- **When:** {dt.datetime.now(dt.timezone.utc).isoformat()}",
        f"- **Mode:** `{report['mode']}`",
        f"- **Steps:** {report['steps']}",
        f"- **Repo:** `{report['repo']}`",
        f"- **Request:** {report['request']}",
        f"- **Files changed:** {len(changed)}",
        f"",
        f"## Changed files",
        f"",
    ]
    if changed:
        for f in changed:
            out.append(f"- `{f}`")
    else:
        out.append("_No files were modified._")

    if "framework" in report:
        out.append(f"\n**Detected framework:** `{report['framework']}`\n")

    if "plan" in report:
        out.append("\n## Plan\n")
        plan = report["plan"]
        out.append(f"**Request summary:** {plan.request_summary}\n")
        out.append("\n**Assumptions:**\n")
        for n in plan.notes:
            out.append(f"- {n}")
        out.append("\n**Edits:**\n")
        for e in plan.edits:
            out.append(f"- `{e.path}` — {e.description}")
        out.append("\n**Verification commands:**\n")
        for c in plan.verify_commands:
            out.append(f"- `{c}`")

    if "verify_log" in report:
        out.append("\n## Verification log\n```\n" + "\n".join(report["verify_log"]) + "\n```\n")

    out.append("\n## Transcript\n")
    out.append(report.get("transcript", "_no transcript captured_"))

    return "\n".join(out)


if __name__ == "__main__":
    sys.exit(main())
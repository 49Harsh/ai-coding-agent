"""Main agent loop.

The loop is a standard ReAct-style cycle:
  - Send messages to the LLM
  - If the LLM returns a tool call, invoke it, append the result, loop.
  - If the LLM returns plain text (the final summary), finish.

For each step we log a JSON line to the log directory so the run can be
replayed and audited. The chat transcript is also kept in memory so the
user can inspect it.

When no API key is available, we fall through to `deterministic.run()`,
which still explores the repo, plans, applies the change, and verifies it.
"""

from __future__ import annotations

import datetime as dt
import json
import shutil
from pathlib import Path
from typing import Any

from .config import AgentConfig
from .deterministic import apply_plan, build_plan, detect_framework, get_repo_summary, verify_plan
from .llm import LLMClient
from .prompts import SYSTEM_PROMPT, build_user_message
from .tools import TOOL_SCHEMAS, invoke


# ----------------------------------------------------------------------
# Logging helpers
# ----------------------------------------------------------------------


def _now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _write_log(log_dir: Path, event: dict[str, Any]) -> None:
    """Append a single JSON event line to today's log file."""
    log_dir.mkdir(parents=True, exist_ok=True)
    fname = log_dir / f"run-{dt.date.today().isoformat()}.jsonl"
    event = {"ts": _now_iso(), **event}
    with fname.open("a", encoding="utf-8") as f:
        f.write(json.dumps(event, ensure_ascii=False) + "\n")


def _collect_current_run_events(log_dir: Path) -> list[dict[str, Any]]:
    """Read all log events written since this process started (best-effort)."""
    fname = log_dir / f"run-{dt.date.today().isoformat()}.jsonl"
    if not fname.exists():
        return []
    events: list[dict[str, Any]] = []
    try:
        with fname.open("r", encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    events.append(json.loads(line.strip()))
                except json.JSONDecodeError:
                    pass
    except OSError:
        pass
    # Return only events from the most recent "start" marker onward
    last_start = 0
    for i, e in enumerate(events):
        if e.get("event") == "start":
            last_start = i
    return events[last_start:]


# ----------------------------------------------------------------------
# Transcript renderer
# ----------------------------------------------------------------------


def render_transcript(messages: list[dict[str, Any]], tool_outputs: list[str]) -> str:
    """Pretty-print the conversation for the terminal and the README."""
    out: list[str] = []
    tool_iter = iter(tool_outputs)
    for msg in messages:
        role = msg.get("role")
        if role == "system":
            continue
        if role == "user":
            content = msg.get("content", "")
            if isinstance(content, list):
                content = "".join(c.get("text", "") for c in content if c.get("type") == "text")
            out.append(f"\n### User\n{content}\n")
        elif role == "assistant":
            content = msg.get("content") or ""
            tool_calls = msg.get("tool_calls") or []
            if content:
                out.append(f"\n### Assistant\n{content}\n")
            for tc in tool_calls:
                fn = tc.get("function", {})
                try:
                    args = json.loads(fn.get("arguments", "{}"))
                except json.JSONDecodeError:
                    args = fn.get("arguments")
                out.append(f"\n**→ Tool call:** `{fn.get('name')}`({json.dumps(args)[:500]})\n")
        elif role == "tool":
            content = msg.get("content", "")
            out.append(f"\n**← Tool result:**\n```\n{content[:1500]}\n```\n")
    return "".join(out)


# ----------------------------------------------------------------------
# Agent
# ----------------------------------------------------------------------


class CodingAgent:
    def __init__(self, config: AgentConfig):
        self.config = config
        self.repo_root = Path(config.repo_path)
        self.llm = LLMClient(config)
        self.messages: list[dict[str, Any]] = []
        self.tool_outputs: list[str] = []
        self.transcript: str = ""

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def run(self) -> dict[str, Any]:
        """Execute the agent on the configured request and return a run report."""
        if not self.repo_root.exists():
            raise FileNotFoundError(f"repo path does not exist: {self.repo_root}")

        log_dir = Path(self.config.log_dir)

        # Always start with a repo summary so the LLM (or the user reading the
        # transcript) has the lay of the land.
        summary = get_repo_summary(self.repo_root, {})
        _write_log(log_dir, {"event": "start", "request": self.config.request, "repo": str(self.repo_root)})
        _write_log(log_dir, {"event": "repo_summary", "content": summary[:8000]})

        framework = detect_framework(self.repo_root)
        _write_log(log_dir, {"event": "framework_detected", "framework": framework})

        if not self.llm.available:
            if not self.config.allow_deterministic_fallback:
                raise RuntimeError(
                    "No LLM API key (set OPENAI_API_KEY) and deterministic fallback is disabled."
                )
            return self._run_deterministic(summary, framework, log_dir)

        return self._run_llm(summary, log_dir)

    # ------------------------------------------------------------------
    # LLM path
    # ------------------------------------------------------------------

    def _run_llm(self, summary: str, log_dir: Path) -> dict[str, Any]:
        self.messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": build_user_message(self.config.request, summary)},
        ]

        for step in range(1, self.config.max_steps + 1):
            _write_log(log_dir, {"event": "step_start", "step": step})

            try:
                resp = self.llm.chat(self.messages, tools=TOOL_SCHEMAS)
            except Exception as e:  # noqa: BLE001 — fall back to deterministic on hard failure
                _write_log(log_dir, {"event": "llm_error", "step": step, "error": repr(e)})
                if self.config.allow_deterministic_fallback:
                    print(f"\n[agent] WARNING: LLM call failed: {e}")
                    print("[agent] WARNING: Falling back to deterministic planner (no AI edits will be made).\n")
                    return self._run_deterministic(summary, "unknown", log_dir)
                raise

            _write_log(log_dir, {"event": "llm_response", "step": step, "content": resp.content[:4000]})

            assistant_msg: dict[str, Any] = {"role": "assistant", "content": resp.content}
            if resp.tool_call:
                assistant_msg["tool_calls"] = [
                    {
                        "id": f"call_{step}",
                        "type": "function",
                        "function": {
                            "name": resp.tool_call.name,
                            "arguments": json.dumps(resp.tool_call.arguments),
                        },
                    }
                ]
            self.messages.append(assistant_msg)

            if not resp.tool_call:
                # Check if LLM wrote a "Summary" without actually calling any write tools.
                # This happens with weaker models that describe changes in text instead of calling tools.
                _write_tools_called = any(
                    e.get("event") == "tool_call" and e.get("name") in ("write_file", "edit_file")
                    for e in _collect_current_run_events(log_dir)
                )
                content_lower = resp.content.lower()
                _looks_like_fake_summary = (
                    "summary" in content_lower
                    and any(kw in content_lower for kw in ("modified", "created", "updated", "added", "changed"))
                    and not _write_tools_called
                    and step <= 4  # only inject reminder early on
                )
                if _looks_like_fake_summary:
                    # Model claimed to have changed files without calling any tool — push back.
                    _write_log(log_dir, {"event": "fake_summary_detected", "step": step})
                    print(f"[agent] Model wrote Summary without calling write_file. Asking it to actually call the tool...")
                    self.messages.append({
                        "role": "user",
                        "content": (
                            "You wrote a Summary but you have NOT called write_file or edit_file yet. "
                            "Your text response does NOT save files to disk. "
                            "You MUST call write_file or edit_file now to actually create/modify the files. "
                            "Please call the tool immediately."
                        ),
                    })
                    continue  # go to next step — let LLM try again with the tool

                # Genuine final answer.
                self.transcript = render_transcript(self.messages, self.tool_outputs)
                _write_log(log_dir, {"event": "complete", "step": step, "transcript_chars": len(self.transcript)})
                return self._build_report(steps=step, mode="llm")

            # Tool call branch
            tool_name = resp.tool_call.name
            tool_args = resp.tool_call.arguments
            _write_log(log_dir, {"event": "tool_call", "step": step, "name": tool_name, "args": tool_args})

            tool_output = invoke(self.repo_root, tool_name, tool_args)
            self.tool_outputs.append(tool_output)
            _write_log(log_dir, {"event": "tool_output", "step": step, "name": tool_name, "output": tool_output[:4000]})

            self.messages.append(
                {
                    "role": "tool",
                    "tool_call_id": f"call_{step}",
                    "name": tool_name,
                    "content": tool_output,
                }
            )

        # Hit the step cap — surface what we have.
        self.transcript = render_transcript(self.messages, self.tool_outputs)
        _write_log(log_dir, {"event": "step_limit", "max_steps": self.config.max_steps})
        return self._build_report(steps=self.config.max_steps, mode="llm", truncated=True)

    # ------------------------------------------------------------------
    # Deterministic path
    # ------------------------------------------------------------------

    def _run_deterministic(self, summary: str, framework: str, log_dir: Path) -> dict[str, Any]:
        plan = build_plan(self.repo_root, self.config.request)
        _write_log(log_dir, {"event": "plan_built", "framework": framework, "edits": [e.path for e in plan.edits], "notes": plan.notes})

        edit_log = apply_plan(self.repo_root, plan)
        _write_log(log_dir, {"event": "edits_applied", "log": edit_log})

        verify_log = verify_plan(self.repo_root, plan)
        _write_log(log_dir, {"event": "verify_results", "log": verify_log})

        self.transcript = self._render_deterministic_transcript(summary, plan, edit_log, verify_log)
        return self._build_report(
            steps=len(plan.edits) + len(plan.verify_commands),
            mode="deterministic",
            framework=framework,
            plan=plan,
            verify_log=verify_log,
        )

    def _render_deterministic_transcript(self, summary: str, plan, edit_log, verify_log) -> str:
        out = ["## Auto-generated repo summary\n```\n" + summary[:4000] + "\n```\n"]
        out.append(f"\n## Plan (framework: `{plan.framework}`)\n")
        out.append(f"Request: {plan.request_summary}\n\n")
        out.append("**Notes / assumptions:**\n")
        for n in plan.notes:
            out.append(f"- {n}\n")
        out.append("\n**Edits:**\n")
        for e in plan.edits:
            out.append(f"- `{e.path}` — {e.description}\n")
        out.append("\n## Applying edits\n```\n" + "\n".join(edit_log) + "\n```\n")
        out.append("\n## Verification\n```\n" + "\n".join(verify_log) + "\n```\n")
        return "".join(out)

    # ------------------------------------------------------------------
    # Reporting
    # ------------------------------------------------------------------

    def _build_report(self, *, steps: int, mode: str, **kwargs) -> dict[str, Any]:
        changed_files = self._changed_files()
        return {
            "mode": mode,
            "steps": steps,
            "request": self.config.request,
            "repo": str(self.repo_root),
            "changed_files": changed_files,
            "transcript": self.transcript,
            **kwargs,
        }

    def _changed_files(self) -> list[str]:
        """Return a sorted list of files modified or created since the run started.

        We compare against a manifest of file hashes written at run start.
        A file is "changed" if it is new or its content hash differs.
        """
        import hashlib

        manifest = self.repo_root / ".agent_manifest.json"
        if not manifest.exists():
            return []
        try:
            before = json.loads(manifest.read_text()) or {}
        except json.JSONDecodeError:
            return []

        after: dict[str, str] = {}
        for p in self.repo_root.rglob("*"):
            if any(part in p.parts for part in (".git", "node_modules")):
                continue
            if p.is_file() and p.name != ".agent_manifest.json":
                rel = str(p.relative_to(self.repo_root))
                after[rel] = hashlib.sha256(p.read_bytes()).hexdigest()

        changed: list[str] = []
        # New or modified
        for rel, h in after.items():
            if before.get(rel) != h:
                changed.append(rel)
        # Removed
        for rel in before:
            if rel not in after:
                changed.append(rel)
        return sorted(set(changed))

    @staticmethod
    def snapshot_repo(repo_root: Path) -> None:
        """Write a manifest of every file in the repo + a content hash.

        We hash every file so we can detect both new files *and* modified ones.
        The manifest itself is excluded from the comparison.
        """
        import hashlib

        files: dict[str, str] = {}
        for p in sorted(repo_root.rglob("*")):
            if any(part in p.parts for part in (".git", "node_modules")):
                continue
            if p.is_file() and p.name != ".agent_manifest.json":
                rel = str(p.relative_to(repo_root))
                h = hashlib.sha256(p.read_bytes()).hexdigest()
                files[rel] = h
        (repo_root / ".agent_manifest.json").write_text(json.dumps(files, indent=2))

    @staticmethod
    def copy_repo(src: Path, dst: Path) -> None:
        """Copy `src` to `dst` (used to create a working tree the agent can edit)."""
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(src, dst)
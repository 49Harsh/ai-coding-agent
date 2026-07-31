"""Tools exposed to the agent.

Tools are plain Python callables that take a dict of arguments and return a
string result (which is what the LLM sees). They are also serialised into the
OpenAI tools schema so the model can call them by name.

Sandboxing
----------
All paths are resolved relative to the configured repo root. The agent cannot
escape that root — `read_file` / `write_file` / `edit_file` will raise if a
resolved path leaves the repo directory.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable


# ----------------------------------------------------------------------
# Path sandboxing
# ----------------------------------------------------------------------


class PathError(RuntimeError):
    pass


def _resolve(repo_root: Path, candidate: str) -> Path:
    """Resolve `candidate` against `repo_root` and refuse to leave it."""
    if not candidate:
        return repo_root
    p = (repo_root / candidate).resolve() if not os.path.isabs(candidate) else Path(candidate).resolve()
    try:
        p.relative_to(repo_root.resolve())
    except ValueError as e:
        raise PathError(f"path '{candidate}' escapes repo root") from e
    return p


# ----------------------------------------------------------------------
# Tool implementations
# ----------------------------------------------------------------------


def list_files(repo_root: Path, args: dict[str, Any]) -> str:
    target = _resolve(repo_root, args.get("path", "."))
    if not target.exists():
        return f"ERROR: directory does not exist: {args.get('path', '.')}"
    if target.is_file():
        return json.dumps({"type": "file", "path": str(target.relative_to(repo_root))})
    entries: list[dict[str, Any]] = []
    for entry in sorted(target.iterdir()):
        if entry.name == ".git":
            continue
        entries.append(
            {
                "name": entry.name,
                "type": "dir" if entry.is_dir() else "file",
                "size": entry.stat().st_size if entry.is_file() else None,
            }
        )
    return json.dumps({"path": str(target.relative_to(repo_root)), "entries": entries}, indent=2)


def read_file(repo_root: Path, args: dict[str, Any]) -> str:
    path = _resolve(repo_root, args["path"])
    if not path.exists():
        return f"ERROR: file does not exist: {args['path']}"
    if path.is_dir():
        return f"ERROR: {args['path']} is a directory, use list_files instead"
    max_lines = int(args.get("max_lines", 400))
    text = path.read_text(errors="replace")
    lines = text.splitlines()
    truncated = len(lines) > max_lines
    body = "\n".join(lines[:max_lines])
    footer = f"\n... [truncated, {len(lines) - max_lines} more lines]" if truncated else ""
    return body + footer


def grep(repo_root: Path, args: dict[str, Any]) -> str:
    pattern = args["pattern"]
    base = _resolve(repo_root, args.get("path", "."))
    include = args.get("include")
    rx = re.compile(pattern)
    matches: list[dict[str, Any]] = []
    file_filter = re.compile(include) if include else None
    for root, _, files in os.walk(base):
        # Skip noisy directories
        if any(skip in root for skip in ("/.git/", "/node_modules/", "/dist/", "/build/")):
            continue
        for fname in files:
            if file_filter and not file_filter.search(fname):
                continue
            fpath = Path(root) / fname
            try:
                content = fpath.read_text(errors="replace")
            except (OSError, UnicodeDecodeError):
                continue
            for i, line in enumerate(content.splitlines(), start=1):
                if rx.search(line):
                    matches.append(
                        {
                            "file": str(fpath.relative_to(repo_root)),
                            "line": i,
                            "match": line.strip()[:200],
                        }
                    )
                    if len(matches) >= 200:
                        return _format_grep(matches, truncated=True)
    return _format_grep(matches, truncated=False)


def _format_grep(matches: list[dict[str, Any]], truncated: bool) -> str:
    if not matches:
        return "No matches."
    out = [f"{m['file']}:{m['line']}: {m['match']}" for m in matches]
    if truncated:
        out.append(f"... [truncated at 200 matches]")
    return "\n".join(out)


def write_file(repo_root: Path, args: dict[str, Any]) -> str:
    path = _resolve(repo_root, args["path"])
    content = args["content"]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    return f"wrote {len(content)} bytes to {args['path']}"


def edit_file(repo_root: Path, args: dict[str, Any]) -> str:
    path = _resolve(repo_root, args["path"])
    if not path.exists():
        return f"ERROR: file does not exist: {args['path']}"
    old = args["old_string"]
    new = args["new_string"]
    text = path.read_text()
    if old not in text:
        return f"ERROR: old_string not found verbatim in {args['path']}"
    occurrences = text.count(old)
    if occurrences > 1 and not args.get("replace_all", False):
        return f"ERROR: old_string matches {occurrences} places — pass replace_all=true or include more context"
    new_text = text.replace(old, new) if args.get("replace_all") else text.replace(old, new, 1)
    path.write_text(new_text)
    return f"edited {args['path']} ({occurrences} replacement{'s' if occurrences != 1 else ''})"


def run_command(repo_root: Path, args: dict[str, Any]) -> str:
    cmd = args["command"]
    timeout = int(args.get("timeout", 60))
    try:
        proc = subprocess.run(
            cmd,
            shell=True,
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as e:
        return f"TIMEOUT after {timeout}s\n--- stdout ---\n{e.stdout or ''}\n--- stderr ---\n{e.stderr or ''}"
    out = proc.stdout or ""
    err = proc.stderr or ""
    code = proc.returncode
    # Truncate huge outputs to keep the context window manageable
    if len(out) > 4000:
        out = out[:4000] + f"\n... [stdout truncated, full length {len(proc.stdout)}]"
    if len(err) > 4000:
        err = err[:4000] + f"\n... [stderr truncated, full length {len(proc.stderr)}]"
    return f"exit={code}\n--- stdout ---\n{out}\n--- stderr ---\n{err}"


def get_repo_summary(repo_root: Path, args: dict[str, Any]) -> str:
    """Build a concise overview of the repo for the LLM."""
    lines: list[str] = []
    lines.append(f"Repo root: {repo_root}")

    # File tree (depth-limited)
    lines.append("\n## File tree")
    for p in sorted(repo_root.rglob("*")):
        if any(part in p.parts for part in (".git", "node_modules", "dist", "build")):
            continue
        rel = p.relative_to(repo_root)
        depth = len(rel.parts)
        if depth > 4:
            continue
        prefix = "  " * (depth - 1) + ("- " if p.is_file() else "+ ")
        lines.append(f"{prefix}{rel}")

    # Manifests
    lines.append("\n## Manifests / config files")
    for name in ("package.json", "pyproject.toml", "requirements.txt", "Cargo.toml", "go.mod", "pom.xml", "build.gradle", "Gemfile"):
        p = repo_root / name
        if p.exists():
            try:
                content = p.read_text(errors="replace")
            except OSError:
                continue
            lines.append(f"\n### {name}\n```\n{content[:2000]}\n```")

    # README
    for readme_name in ("README.md", "Readme.md", "readme.md"):
        p = repo_root / readme_name
        if p.exists():
            lines.append(f"\n### {readme_name}\n```\n{p.read_text(errors='replace')[:1500]}\n```")
            break

    return "\n".join(lines)


# ----------------------------------------------------------------------
# Registry
# ----------------------------------------------------------------------


TOOL_FUNCTIONS: dict[str, Callable[[Path, dict[str, Any]], str]] = {
    "list_files": list_files,
    "read_file": read_file,
    "grep": grep,
    "write_file": write_file,
    "edit_file": edit_file,
    "run_command": run_command,
    "get_repo_summary": get_repo_summary,
}


TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "list_files",
            "description": "List the contents of a directory relative to the repo root. Returns directories and files with sizes.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Directory path relative to repo root. Default '.'."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read the contents of a text file. The result is truncated to max_lines (default 400).",
            "parameters": {
                "type": "object",
                "required": ["path"],
                "properties": {
                    "path": {"type": "string", "description": "File path relative to repo root."},
                    "max_lines": {"type": "integer", "description": "Maximum number of lines to return.", "default": 400},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "grep",
            "description": "Search for a regex pattern across files. Returns matches as 'file:line: text'.",
            "parameters": {
                "type": "object",
                "required": ["pattern"],
                "properties": {
                    "pattern": {"type": "string", "description": "Regex pattern to search for."},
                    "path": {"type": "string", "description": "Directory to search in, relative to repo root. Default '.'."},
                    "include": {"type": "string", "description": "Optional regex for filenames to include (e.g. '\\.js$')."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Create or overwrite a file with the given content.",
            "parameters": {
                "type": "object",
                "required": ["path", "content"],
                "properties": {
                    "path": {"type": "string", "description": "File path relative to repo root."},
                    "content": {"type": "string", "description": "The full file contents to write."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": "Targeted edit. Replace old_string with new_string verbatim. old_string must appear exactly once unless replace_all=true.",
            "parameters": {
                "type": "object",
                "required": ["path", "old_string", "new_string"],
                "properties": {
                    "path": {"type": "string"},
                    "old_string": {"type": "string"},
                    "new_string": {"type": "string"},
                    "replace_all": {"type": "boolean", "default": False},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_command",
            "description": "Run a shell command in the repo root. Returns exit code + stdout + stderr.",
            "parameters": {
                "type": "object",
                "required": ["command"],
                "properties": {
                    "command": {"type": "string"},
                    "timeout": {"type": "integer", "default": 60},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_repo_summary",
            "description": "Return a high-level overview of the repo: file tree, manifest excerpts, and README excerpt.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
]


def invoke(repo_root: Path, name: str, arguments: dict[str, Any]) -> str:
    fn = TOOL_FUNCTIONS.get(name)
    if not fn:
        return f"ERROR: unknown tool '{name}'"
    try:
        return fn(repo_root, arguments or {})
    except PathError as e:
        return f"ERROR (path sandbox): {e}"
    except Exception as e:  # noqa: BLE001 — surface all failures to the model
        return f"ERROR: {type(e).__name__}: {e}"
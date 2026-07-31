"""Configuration for the AI coding agent.

The agent is LLM-agnostic. It uses an OpenAI-compatible Chat Completions API.
Override the base URL to talk to OpenRouter, Together, Ollama (e.g. http://localhost:11434/v1),
Azure OpenAI, vLLM, or any other compatible endpoint.

If no API key is set, the agent falls back to a deterministic, rule-based planner
that still demonstrates the full exploration -> plan -> modify -> verify workflow.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class AgentConfig:
    # ----- LLM -----
    api_key: str = field(default_factory=lambda: os.getenv("OPENAI_API_KEY", ""))
    base_url: str = field(default_factory=lambda: os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1"))
    model: str = field(default_factory=lambda: os.getenv("OPENAI_MODEL", "gpt-4o-mini"))
    temperature: float = 0.0
    max_llm_retries: int = 3

    # ----- Loop -----
    max_steps: int = 25  # hard cap on tool turns to prevent runaway loops
    max_tokens_per_call: int = 4096

    # ----- Workspace -----
    # By default the agent edits a working copy under <repo>/../workspace/target
    # so the original repo is left untouched.
    repo_path: str = ""

    # ----- Behavior -----
    request: str = ""
    # When the LLM is unavailable we run a deterministic planner that still
    # produces a working change. Useful for CI smoke tests and offline demos.
    allow_deterministic_fallback: bool = True

    # ----- Output -----
    log_dir: str = "logs"
    verbose: bool = True


def load_config(**overrides) -> AgentConfig:
    cfg = AgentConfig(**overrides)
    if cfg.repo_path:
        cfg.repo_path = str(Path(cfg.repo_path).resolve())
    Path(cfg.log_dir).mkdir(parents=True, exist_ok=True)
    return cfg
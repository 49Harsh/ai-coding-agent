"""LLM client — Google Gemini.

Uses Gemini's OpenAI-compatible /chat/completions endpoint:
  https://generativelanguage.googleapis.com/v1beta/openai/chat/completions

No external SDK dependency — uses urllib so the agent has zero install cost
beyond the Python standard library.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any

from .config import AgentConfig


class LLMError(RuntimeError):
    pass


@dataclass
class ToolCall:
    name: str
    arguments: dict[str, Any]
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class LLMResponse:
    content: str
    tool_call: ToolCall | None = None
    raw: dict[str, Any] = field(default_factory=dict)


class LLMClient:
    def __init__(self, config: AgentConfig):
        self.config = config
        self.last_request: dict[str, Any] | None = None

    @property
    def available(self) -> bool:
        return bool(self.config.api_key)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        """Send a chat completion request and parse the response.

        Returns either a free-form `content` string OR a single `tool_call`
        (we instruct the model to emit one tool call per turn).
        """
        if not self.available:
            raise LLMError(
                "No Gemini API key configured. Set GEMINI_API_KEY or run with "
                "--deterministic to use the built-in rule-based planner."
            )

        payload: dict[str, Any] = {
            "model": self.config.model,
            "messages": messages,
            "temperature": self.config.temperature,
            "max_tokens": self.config.max_tokens_per_call,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        self.last_request = payload

        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            f"{self.config.base_url.rstrip('/')}/chat/completions",
            data=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.config.api_key}",
            },
        )

        last_err: Exception | None = None
        for attempt in range(1, self.config.max_llm_retries + 1):
            try:
                with urllib.request.urlopen(req, timeout=120) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                return self._parse_response(data)
            except urllib.error.HTTPError as e:
                last_err = e
                if e.code == 429:
                    wait = 2 ** attempt  # 2s, 4s, 8s ...
                    print(f"[llm] Rate limited (429). Waiting {wait}s before retry {attempt}/{self.config.max_llm_retries}...")
                    time.sleep(wait)
                elif attempt == self.config.max_llm_retries:
                    break
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
                last_err = e
                if attempt == self.config.max_llm_retries:
                    break

        raise LLMError(f"LLM request failed after {self.config.max_llm_retries} attempts: {last_err}")

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _parse_response(self, data: dict[str, Any]) -> LLMResponse:
        choices = data.get("choices") or []
        if not choices:
            raise LLMError(f"LLM returned no choices: {data}")
        choice = choices[0]
        message = choice.get("message") or {}
        content = message.get("content") or ""
        tool_calls = message.get("tool_calls") or []
        tool_call = None
        if tool_calls:
            tc = tool_calls[0]
            fn = tc.get("function") or {}
            name = fn.get("name", "")
            args_raw = fn.get("arguments", "{}")
            try:
                args = json.loads(args_raw) if isinstance(args_raw, str) else (args_raw or {})
            except json.JSONDecodeError:
                args = {}
            tool_call = ToolCall(name=name, arguments=args, raw=tc)
        return LLMResponse(content=content, tool_call=tool_call, raw=data)
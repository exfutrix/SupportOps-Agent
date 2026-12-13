"""OpenAI-compatible LLM client with injectable base for offline tests."""

from __future__ import annotations

import json
import os
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

import httpx

from supportops.config import load_env


@dataclass
class LLMToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class LLMCompletion:
    content: str | None = None
    tool_calls: list[LLMToolCall] = field(default_factory=list)


class BaseLLMClient(ABC):
    @abstractmethod
    def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMCompletion:
        """Run one chat completion turn. May raise on transport/API failure."""


class OpenAICompatibleLLMClient(BaseLLMClient):
    """HTTP client for OpenAI-compatible /chat/completions (e.g. DeepSeek)."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
        timeout: float = 60.0,
    ) -> None:
        # Default >= 60s so local Ollama cold-start / long generations do not
        # spuriously trip orchestrator handoff on transport timeout.
        load_env()
        self.base_url = (base_url or os.environ.get("LLM_BASE_URL", "")).rstrip("/")
        self.api_key = api_key if api_key is not None else os.environ.get("LLM_API_KEY", "")
        self.model = model or os.environ.get("LLM_MODEL", "deepseek-chat")
        self.timeout = max(float(timeout), 60.0)

    def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMCompletion:
        if not self.base_url:
            raise RuntimeError("LLM_BASE_URL is not configured")
        if not self.api_key:
            raise RuntimeError("LLM_API_KEY is not configured")
        if "example.com" in self.base_url.lower():
            raise RuntimeError(
                "LLM_BASE_URL still uses api.example.com placeholder; "
                "set a real OpenAI-compatible endpoint in .env"
            )

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        # Accept either ".../v1" or a full ".../v1/chat/completions" base.
        if self.base_url.endswith("/chat/completions"):
            url = self.base_url
        else:
            url = f"{self.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()

        choice = data["choices"][0]["message"]
        content = choice.get("content")
        raw_calls = choice.get("tool_calls") or []
        tool_calls: list[LLMToolCall] = []
        for raw in raw_calls:
            fn = raw.get("function") or {}
            args_raw = fn.get("arguments") or "{}"
            if isinstance(args_raw, str):
                try:
                    arguments = json.loads(args_raw)
                except json.JSONDecodeError:
                    arguments = {"_raw": args_raw}
            else:
                arguments = dict(args_raw)
            tool_calls.append(
                LLMToolCall(
                    id=str(raw.get("id") or "call"),
                    name=str(fn.get("name") or ""),
                    arguments=arguments,
                )
            )
        return LLMCompletion(content=content, tool_calls=tool_calls)

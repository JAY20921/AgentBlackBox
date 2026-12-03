"""Instrument OpenAI-compatible clients (OpenAI, Ollama, vLLM, LM Studio, ...).

    client = abb.wrap_openai(OpenAI())   # or AsyncOpenAI()

Patches ``client.chat.completions.create`` on that instance only. Streaming responses are
passed through chunk by chunk and recorded when the stream is exhausted or closed.
Calls made outside a run are not recorded.
"""

from __future__ import annotations

from typing import Any, TypeVar

from agentblackbox.adapters._stream import WRAPPED_MARKER, instrument_create
from agentblackbox.llm import finish_chat_span, start_chat_span
from agentblackbox.messages import openai_input_messages, openai_output_messages
from agentblackbox.serialize import to_jsonable
from agentblackbox.tracing import Span

C = TypeVar("C")


def _guess_provider(client: Any) -> str:
    base_url = str(getattr(client, "base_url", "") or "")
    if ":11434" in base_url or "ollama" in base_url:
        return "ollama"
    if "openai.com" in base_url or not base_url:
        return "openai"
    return "openai_compatible"


def _start(kwargs: dict[str, Any], provider: str) -> Span:
    return start_chat_span(
        provider=provider,
        model=kwargs.get("model"),
        request=to_jsonable(kwargs),
        input_messages=openai_input_messages(kwargs.get("messages")),
    )


def _finish(span: Span, response: Any) -> None:
    data = to_jsonable(response)
    if not isinstance(data, dict):
        data = {"raw": data}
    usage = data.get("usage") or {}
    finish_chat_span(
        span,
        response=data,
        output_messages=openai_output_messages(data),
        input_tokens=usage.get("prompt_tokens"),
        output_tokens=usage.get("completion_tokens"),
        response_model=data.get("model"),
        response_id=data.get("id"),
    )


class _StreamAccumulator:
    """Rebuilds a ``chat.completion`` dict from ``chat.completion.chunk`` events."""

    def __init__(self) -> None:
        self.id: str | None = None
        self.model: str | None = None
        self.usage: dict[str, Any] | None = None
        self.choices: dict[int, dict[str, Any]] = {}

    def add(self, chunk: Any) -> None:
        data = to_jsonable(chunk)
        if not isinstance(data, dict):
            return
        self.id = self.id or data.get("id")
        self.model = self.model or data.get("model")
        if data.get("usage"):
            self.usage = data["usage"]
        for choice in data.get("choices") or []:
            acc = self.choices.setdefault(
                choice.get("index", 0),
                {"role": "assistant", "content": "", "tool_calls": {}, "finish_reason": None},
            )
            delta = choice.get("delta") or {}
            if delta.get("role"):
                acc["role"] = delta["role"]
            if delta.get("content"):
                acc["content"] += delta["content"]
            for call in delta.get("tool_calls") or []:
                slot = acc["tool_calls"].setdefault(
                    call.get("index", 0),
                    {"id": None, "type": "function", "function": {"name": "", "arguments": ""}},
                )
                if call.get("id"):
                    slot["id"] = call["id"]
                fn = call.get("function") or {}
                if fn.get("name"):
                    slot["function"]["name"] += fn["name"]
                if fn.get("arguments"):
                    slot["function"]["arguments"] += fn["arguments"]
            if choice.get("finish_reason"):
                acc["finish_reason"] = choice["finish_reason"]

    def response(self) -> dict[str, Any]:
        choices = []
        for index, acc in sorted(self.choices.items()):
            message: dict[str, Any] = {"role": acc["role"], "content": acc["content"] or None}
            if acc["tool_calls"]:
                message["tool_calls"] = [v for _, v in sorted(acc["tool_calls"].items())]
            choices.append(
                {"index": index, "message": message, "finish_reason": acc["finish_reason"]}
            )
        return {
            "id": self.id,
            "object": "chat.completion",
            "model": self.model,
            "choices": choices,
            "usage": self.usage,
        }


def wrap_openai(client: C, *, provider: str | None = None) -> C:
    """Instrument ``client.chat.completions.create`` (sync or async client). Idempotent."""
    completions: Any = client.chat.completions  # type: ignore[attr-defined]
    if getattr(completions.create, WRAPPED_MARKER, False):
        return client
    provider_name = provider or _guess_provider(client)
    completions.create = instrument_create(
        completions.create,
        lambda kwargs: _start(kwargs, provider_name),
        _finish,
        _StreamAccumulator,
    )
    return client

"""Instrument OpenAI-compatible clients (OpenAI, Ollama, vLLM, LM Studio, ...).

    client = abb.wrap_openai(OpenAI())   # or AsyncOpenAI()

Patches ``client.chat.completions.create`` on that instance only. Streaming responses are
passed through chunk by chunk and recorded when the stream is exhausted or closed.
Calls made outside a run are not recorded.
"""

from __future__ import annotations

from typing import Any, TypeVar

from agentblackbox.adapters._stream import (
    WRAPPED_MARKER,
    instrument_create,
    is_async_resource,
    iterate,
)
from agentblackbox.llm import finish_chat_span, start_chat_span
from agentblackbox.messages import openai_input_messages, openai_output_messages
from agentblackbox.serialize import to_jsonable
from agentblackbox.tracing import Span

C = TypeVar("C")

API = "openai.chat.completions"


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


def _build_response(raw: dict[str, Any]) -> Any:
    """A recorded ``chat.completion`` dict as a typed ``ChatCompletion`` (full-mode replay)."""
    from openai.types.chat import ChatCompletion

    data = {**raw, "object": "chat.completion"}
    data["id"] = data.get("id") or "chatcmpl-replay"
    data["created"] = data.get("created") or 0
    data["model"] = data.get("model") or ""
    return ChatCompletion.model_validate(data)


def _build_stream(raw: dict[str, Any], is_async: bool) -> Any:
    """A recorded response as a one-chunk stream (full-mode replay of ``stream=True``)."""
    from openai.types.chat import ChatCompletionChunk

    choices = []
    for choice in raw.get("choices") or []:
        message = choice.get("message") or {}
        delta: dict[str, Any] = {"role": message.get("role") or "assistant"}
        if message.get("content"):
            delta["content"] = message["content"]
        if message.get("tool_calls"):
            delta["tool_calls"] = [
                {
                    "index": i,
                    "id": call.get("id"),
                    "type": call.get("type") or "function",
                    "function": call.get("function"),
                }
                for i, call in enumerate(message["tool_calls"])
            ]
        choices.append(
            {
                "index": choice.get("index", 0),
                "delta": delta,
                "finish_reason": choice.get("finish_reason"),
            }
        )
    chunk = ChatCompletionChunk.model_validate(
        {
            "id": raw.get("id") or "chatcmpl-replay",
            "object": "chat.completion.chunk",
            "created": raw.get("created") or 0,
            "model": raw.get("model") or "",
            "choices": choices,
            "usage": raw.get("usage"),
        }
    )
    return iterate([chunk], is_async)


def wrap_openai(client: C, *, provider: str | None = None) -> C:
    """Instrument ``client.chat.completions.create`` (sync or async client). Idempotent."""
    completions: Any = client.chat.completions  # type: ignore[attr-defined]
    if getattr(completions.create, WRAPPED_MARKER, False):
        return client
    provider_name = provider or _guess_provider(client)
    completions.create = instrument_create(
        completions.create,
        api=API,
        is_async=is_async_resource(completions),
        start=lambda kwargs: _start(kwargs, provider_name),
        finish=_finish,
        accumulator_factory=_StreamAccumulator,
        build_response=_build_response,
        build_stream=_build_stream,
    )
    return client

"""Test helpers: capture spans in memory, inspect them, and a scripted fake LLM."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from agentblackbox import config as _config
from agentblackbox.exporter import InMemoryExporter


@contextmanager
def capture_spans() -> Iterator[InMemoryExporter]:
    """Send every span to an in-memory exporter inside the block, then restore the old config."""
    previous = _config._config
    exporter = InMemoryExporter()
    _config.configure(exporter=exporter)
    try:
        yield exporter
    finally:
        _config._config = previous


def by_kind(spans: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    return [s for s in spans if s["kind"] == kind]


def root_of(spans: list[dict[str, Any]]) -> dict[str, Any]:
    """The single root span (no parent). Raises AssertionError otherwise."""
    roots = [s for s in spans if s["parent_span_id"] is None]
    if len(roots) != 1:
        raise AssertionError(f"expected exactly one root span, got {len(roots)}")
    return roots[0]


# ------------------------------------------------------------------ scripted LLM
ScriptedReply = str | dict[str, Any]
Policy = Callable[[list[dict[str, Any]], dict[str, Any]], ScriptedReply]


class ScriptedLLM:
    """A deterministic fake OpenAI-compatible chat model, for tests, CI and offline demos.

    ``policy(messages, request)`` returns the assistant reply: a string, or a dict with
    ``content`` and/or ``tool_calls`` (``[{"name": ..., "arguments": {...}}]``)::

        llm = ScriptedLLM(lambda messages, request: "hello")
        client = abb.wrap_openai(llm.openai_client())

    Every request body is kept in ``requests``. Needs the ``openai`` package.
    """

    def __init__(self, policy: Policy) -> None:
        self.policy = policy
        self.requests: list[dict[str, Any]] = []
        self._lock = threading.Lock()

    @property
    def calls(self) -> int:
        return len(self.requests)

    def reply(self, body: dict[str, Any]) -> dict[str, Any]:
        """The ``chat.completion`` response for a request body."""
        with self._lock:
            self.requests.append(body)
            number = len(self.requests)
        messages = list(body.get("messages") or [])
        answer = self.policy(messages, body)
        if isinstance(answer, str):
            answer = {"content": answer}
        message: dict[str, Any] = {"role": "assistant", "content": answer.get("content")}
        calls = answer.get("tool_calls") or []
        if calls:
            message["tool_calls"] = [
                {
                    "id": call.get("id") or f"call_{number}_{i}",
                    "type": "function",
                    "function": {
                        "name": call["name"],
                        "arguments": call["arguments"]
                        if isinstance(call.get("arguments"), str)
                        else json.dumps(call.get("arguments") or {}),
                    },
                }
                for i, call in enumerate(calls)
            ]
        prompt_tokens = sum(len(str(m.get("content") or "")) for m in messages) // 4 + 1
        completion_tokens = len(str(message.get("content") or "")) // 4 + 1 + 10 * len(calls)
        return {
            "id": f"chatcmpl-scripted-{number}",
            "object": "chat.completion",
            "created": 0,
            "model": body.get("model") or "scripted",
            "choices": [
                {
                    "index": 0,
                    "message": message,
                    "finish_reason": "tool_calls" if calls else "stop",
                }
            ],
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
            },
        }

    def _stream_body(self, response: dict[str, Any]) -> str:
        choice = response["choices"][0]
        delta = dict(choice["message"])
        if "tool_calls" in delta:
            delta["tool_calls"] = [{"index": i, **c} for i, c in enumerate(delta["tool_calls"])]
        chunk = {
            **response,
            "object": "chat.completion.chunk",
            "choices": [{"index": 0, "delta": delta, "finish_reason": choice["finish_reason"]}],
        }
        return f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n"

    def handle(self, request: Any) -> Any:
        """An ``httpx2`` MockTransport handler."""
        import httpx2

        body = json.loads(request.content)
        response = self.reply(body)
        if body.get("stream"):
            return httpx2.Response(
                200,
                text=self._stream_body(response),
                headers={"content-type": "text/event-stream"},
            )
        return httpx2.Response(200, json=response)

    def openai_client(
        self, *, async_client: bool = False, base_url: str = "http://scripted.invalid/v1"
    ) -> Any:
        """An ``OpenAI`` (or ``AsyncOpenAI``) client whose requests this policy answers."""
        import httpx2
        from openai import AsyncOpenAI, OpenAI

        transport = httpx2.MockTransport(self.handle)
        if async_client:
            return AsyncOpenAI(
                base_url=base_url,
                api_key="scripted",
                http_client=httpx2.AsyncClient(transport=transport),
            )
        return OpenAI(
            base_url=base_url, api_key="scripted", http_client=httpx2.Client(transport=transport)
        )

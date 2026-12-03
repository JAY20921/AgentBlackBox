"""Adapters exercised through the real OpenAI / Anthropic SDKs with a mocked HTTP transport.

Both SDKs are built on ``httpx2``, so the mock transports come from there.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any

import anthropic
import httpx2
import openai
import pytest

import agentblackbox as abb
from agentblackbox import semconv as sc
from agentblackbox.testing import by_kind

Handler = Callable[[httpx2.Request], httpx2.Response]

OPENAI_COMPLETION = {
    "id": "chatcmpl-1",
    "object": "chat.completion",
    "created": 1,
    "model": "gpt-4o-mini-2024-07-18",
    "choices": [
        {
            "index": 0,
            "finish_reason": "tool_calls",
            "message": {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "search", "arguments": '{"q": "paris"}'},
                    }
                ],
            },
        }
    ],
    "usage": {"prompt_tokens": 12, "completion_tokens": 7, "total_tokens": 19},
}


def sse(events: list[str]) -> httpx2.Response:
    return httpx2.Response(
        200, content="".join(events).encode(), headers={"content-type": "text/event-stream"}
    )


def openai_chunks() -> httpx2.Response:
    base = {"id": "c1", "object": "chat.completion.chunk", "created": 1, "model": "llama3"}
    chunks = [
        {**base, "choices": [{"index": 0, "delta": {"role": "assistant", "content": "Hel"}}]},
        {**base, "choices": [{"index": 0, "delta": {"content": "lo"}}]},
        {
            **base,
            "choices": [
                {
                    "index": 0,
                    "delta": {
                        "tool_calls": [
                            {
                                "index": 0,
                                "id": "t1",
                                "function": {"name": "calc", "arguments": '{"x"'},
                            }
                        ]
                    },
                }
            ],
        },
        {
            **base,
            "choices": [
                {
                    "index": 0,
                    "delta": {"tool_calls": [{"index": 0, "function": {"arguments": ": 1}"}}]},
                }
            ],
        },
        {**base, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
        {
            **base,
            "choices": [],
            "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
        },
    ]
    return sse([f"data: {json.dumps(c)}\n\n" for c in chunks] + ["data: [DONE]\n\n"])


def openai_client(handler: Handler, base_url: str = "http://mock/v1") -> openai.OpenAI:
    return openai.OpenAI(
        api_key="sk-test",
        base_url=base_url,
        http_client=httpx2.Client(transport=httpx2.MockTransport(handler)),
        max_retries=0,
    )


def test_openai_chat_completion_is_recorded(exporter: abb.InMemoryExporter) -> None:
    client = abb.wrap_openai(openai_client(lambda r: httpx2.Response(200, json=OPENAI_COMPLETION)))
    assert abb.wrap_openai(client) is client  # idempotent

    messages: list[Any] = [
        {"role": "system", "content": "be brief"},
        {"role": "user", "content": "capital of france?"},
        {"role": "tool", "tool_call_id": "call_0", "content": "earlier result"},
    ]
    with abb.run("agent"):
        resp = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=messages,
            temperature=0.2,
            seed=7,
            tools=[{"type": "function", "function": {"name": "search", "parameters": {}}}],
        )
    assert resp.choices[0].message.tool_calls is not None

    chat = by_kind(exporter.spans, "chat")[0]
    a = chat["attributes"]
    assert chat["name"] == "chat gpt-4o-mini"
    assert a[sc.GEN_AI_PROVIDER_NAME] == "openai_compatible"
    assert a[sc.GEN_AI_REQUEST_MODEL] == "gpt-4o-mini"
    assert a[sc.GEN_AI_RESPONSE_MODEL] == "gpt-4o-mini-2024-07-18"
    assert a[sc.GEN_AI_REQUEST_TEMPERATURE] == 0.2
    assert a[sc.GEN_AI_REQUEST_SEED] == 7
    assert a[sc.GEN_AI_USAGE_INPUT_TOKENS] == 12
    assert a[sc.GEN_AI_USAGE_OUTPUT_TOKENS] == 7
    assert a[sc.GEN_AI_RESPONSE_FINISH_REASONS] == ["tool_calls"]
    assert a[sc.GEN_AI_RESPONSE_ID] == "chatcmpl-1"
    assert a[sc.GEN_AI_TOOL_DEFINITIONS][0]["function"]["name"] == "search"
    assert a[sc.GEN_AI_INPUT_MESSAGES] == [
        {"role": "system", "parts": [{"type": "text", "content": "be brief"}]},
        {"role": "user", "parts": [{"type": "text", "content": "capital of france?"}]},
        {
            "role": "tool",
            "parts": [{"type": "tool_call_response", "id": "call_0", "response": "earlier result"}],
        },
    ]
    assert a[sc.GEN_AI_OUTPUT_MESSAGES] == [
        {
            "role": "assistant",
            "parts": [
                {"type": "tool_call", "id": "call_1", "name": "search", "arguments": {"q": "paris"}}
            ],
            "finish_reason": "tool_calls",
        }
    ]
    assert a[sc.ABB_LLM_REQUEST]["model"] == "gpt-4o-mini"
    assert a[sc.ABB_LLM_RESPONSE]["id"] == "chatcmpl-1"


def test_openai_not_recorded_outside_run(exporter: abb.InMemoryExporter) -> None:
    client = abb.wrap_openai(openai_client(lambda r: httpx2.Response(200, json=OPENAI_COMPLETION)))
    client.chat.completions.create(model="m", messages=[{"role": "user", "content": "hi"}])
    assert exporter.spans == []


def test_openai_error_is_recorded(exporter: abb.InMemoryExporter) -> None:
    client = abb.wrap_openai(
        openai_client(lambda r: httpx2.Response(400, json={"error": {"message": "bad model"}}))
    )
    with pytest.raises(openai.BadRequestError), abb.run("agent"):
        client.chat.completions.create(model="nope", messages=[])
    chat = by_kind(exporter.spans, "chat")[0]
    assert chat["status"] == "error"
    assert chat["error"]["type"] == "BadRequestError"


def test_openai_streaming_is_accumulated(exporter: abb.InMemoryExporter) -> None:
    client = abb.wrap_openai(
        openai_client(lambda r: openai_chunks(), base_url="http://localhost:11434/v1")
    )
    with abb.run("agent"):
        stream = client.chat.completions.create(
            model="llama3", messages=[{"role": "user", "content": "hi"}], stream=True
        )
        text = "".join(c.choices[0].delta.content or "" for c in stream if c.choices)
    assert text == "Hello"

    a = by_kind(exporter.spans, "chat")[0]["attributes"]
    assert a[sc.GEN_AI_PROVIDER_NAME] == "ollama"
    assert a[sc.ABB_STREAMING] is True
    assert a[sc.GEN_AI_USAGE_INPUT_TOKENS] == 5
    assert a[sc.GEN_AI_OUTPUT_MESSAGES] == [
        {
            "role": "assistant",
            "parts": [
                {"type": "text", "content": "Hello"},
                {"type": "tool_call", "id": "t1", "name": "calc", "arguments": {"x": 1}},
            ],
            "finish_reason": "stop",
        }
    ]


def test_async_openai_client(exporter: abb.InMemoryExporter) -> None:
    async def main() -> None:
        client = abb.wrap_openai(
            openai.AsyncOpenAI(
                api_key="sk",
                base_url="http://mock/v1",
                http_client=httpx2.AsyncClient(
                    transport=httpx2.MockTransport(
                        lambda r: httpx2.Response(200, json=OPENAI_COMPLETION)
                    )
                ),
            )
        )
        stream_client = abb.wrap_openai(
            openai.AsyncOpenAI(
                api_key="sk",
                base_url="http://mock/v1",
                http_client=httpx2.AsyncClient(
                    transport=httpx2.MockTransport(lambda r: openai_chunks())
                ),
            )
        )
        with abb.run("agent"):
            await client.chat.completions.create(model="gpt-4o", messages=[])
            stream = await stream_client.chat.completions.create(
                model="llama3", messages=[], stream=True
            )
            async with stream:
                async for _ in stream:
                    pass

    asyncio.run(main())
    chats = by_kind(exporter.spans, "chat")
    assert len(chats) == 2
    assert {c["attributes"][sc.GEN_AI_USAGE_OUTPUT_TOKENS] for c in chats} == {7, 2}


# ------------------------------------------------------------------ Anthropic
ANTHROPIC_MESSAGE = {
    "id": "msg_1",
    "type": "message",
    "role": "assistant",
    "model": "claude-sonnet-4-5",
    "content": [
        {"type": "text", "text": "Let me check."},
        {"type": "tool_use", "id": "tu_1", "name": "search", "input": {"q": "paris"}},
    ],
    "stop_reason": "tool_use",
    "stop_sequence": None,
    "usage": {"input_tokens": 20, "output_tokens": 9},
}


def anthropic_client(handler: Handler) -> anthropic.Anthropic:
    return anthropic.Anthropic(
        api_key="sk-ant",
        base_url="http://mock",
        http_client=httpx2.Client(transport=httpx2.MockTransport(handler)),
        max_retries=0,
    )


def test_anthropic_message_is_recorded(exporter: abb.InMemoryExporter) -> None:
    client = abb.wrap_anthropic(
        anthropic_client(lambda r: httpx2.Response(200, json=ANTHROPIC_MESSAGE))
    )
    with abb.run("agent"):
        client.messages.create(
            model="claude-sonnet-4-5",
            max_tokens=100,
            system="be brief",
            messages=[
                {"role": "user", "content": "capital?"},
                {
                    "role": "user",
                    "content": [{"type": "tool_result", "tool_use_id": "tu_0", "content": "Paris"}],
                },
            ],
        )
    a = by_kind(exporter.spans, "chat")[0]["attributes"]
    assert a[sc.GEN_AI_PROVIDER_NAME] == "anthropic"
    assert a[sc.GEN_AI_REQUEST_MAX_TOKENS] == 100
    assert a[sc.GEN_AI_USAGE_INPUT_TOKENS] == 20
    assert a[sc.GEN_AI_USAGE_OUTPUT_TOKENS] == 9
    assert a[sc.GEN_AI_RESPONSE_FINISH_REASONS] == ["tool_use"]
    assert a[sc.GEN_AI_INPUT_MESSAGES][0] == {
        "role": "system",
        "parts": [{"type": "text", "content": "be brief"}],
    }
    assert a[sc.GEN_AI_INPUT_MESSAGES][2]["parts"] == [
        {"type": "tool_call_response", "id": "tu_0", "response": "Paris"}
    ]
    assert a[sc.GEN_AI_OUTPUT_MESSAGES][0]["parts"] == [
        {"type": "text", "content": "Let me check."},
        {"type": "tool_call", "id": "tu_1", "name": "search", "arguments": {"q": "paris"}},
    ]


def test_anthropic_streaming_is_accumulated(exporter: abb.InMemoryExporter) -> None:
    events = [
        (
            "message_start",
            {
                "type": "message_start",
                "message": {
                    **ANTHROPIC_MESSAGE,
                    "content": [],
                    "stop_reason": None,
                    "usage": {"input_tokens": 20, "output_tokens": 1},
                },
            },
        ),
        (
            "content_block_start",
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {"type": "text", "text": ""},
            },
        ),
        (
            "content_block_delta",
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": "Hi "},
            },
        ),
        (
            "content_block_delta",
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": "there"},
            },
        ),
        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
        (
            "content_block_start",
            {
                "type": "content_block_start",
                "index": 1,
                "content_block": {"type": "tool_use", "id": "tu_2", "name": "calc", "input": {}},
            },
        ),
        (
            "content_block_delta",
            {
                "type": "content_block_delta",
                "index": 1,
                "delta": {"type": "input_json_delta", "partial_json": '{"x": '},
            },
        ),
        (
            "content_block_delta",
            {
                "type": "content_block_delta",
                "index": 1,
                "delta": {"type": "input_json_delta", "partial_json": "2}"},
            },
        ),
        ("content_block_stop", {"type": "content_block_stop", "index": 1}),
        (
            "message_delta",
            {
                "type": "message_delta",
                "delta": {"stop_reason": "tool_use", "stop_sequence": None},
                "usage": {"output_tokens": 15},
            },
        ),
        ("message_stop", {"type": "message_stop"}),
    ]
    body = [f"event: {name}\ndata: {json.dumps(data)}\n\n" for name, data in events]
    client = abb.wrap_anthropic(anthropic_client(lambda r: sse(body)))
    with abb.run("agent"):
        stream = client.messages.create(
            model="claude-sonnet-4-5", max_tokens=50, messages=[], stream=True
        )
        assert len(list(stream)) == len(events)
    a = by_kind(exporter.spans, "chat")[0]["attributes"]
    assert a[sc.GEN_AI_USAGE_OUTPUT_TOKENS] == 15
    assert a[sc.GEN_AI_RESPONSE_FINISH_REASONS] == ["tool_use"]
    assert a[sc.GEN_AI_OUTPUT_MESSAGES][0]["parts"] == [
        {"type": "text", "content": "Hi there"},
        {"type": "tool_call", "id": "tu_2", "name": "calc", "arguments": {"x": 2}},
    ]


def test_stream_creation_failure_ends_span(exporter: abb.InMemoryExporter) -> None:
    client = abb.wrap_anthropic(anthropic_client(lambda r: httpx2.Response(500, json={})))
    with pytest.raises(anthropic.InternalServerError), abb.run("agent"):
        client.messages.create(model="m", max_tokens=1, messages=[], stream=True)
    chat = by_kind(exporter.spans, "chat")[0]
    assert chat["status"] == "error"
    assert chat["end_time"] is not None


def test_stream_closed_early_still_records_partial_output(exporter: abb.InMemoryExporter) -> None:
    client = abb.wrap_openai(openai_client(lambda r: openai_chunks()))
    with abb.run("agent"):
        stream = client.chat.completions.create(model="llama3", messages=[], stream=True)
        with stream:
            first = next(iter(stream))
            assert first.choices[0].delta.content == "Hel"
    chat = by_kind(exporter.spans, "chat")[0]
    assert chat["status"] == "ok"
    assert chat["end_time"] is not None
    parts = chat["attributes"][sc.GEN_AI_OUTPUT_MESSAGES][0]["parts"]
    assert parts == [{"type": "text", "content": "Hel"}]


def test_async_client_error_is_recorded(exporter: abb.InMemoryExporter) -> None:
    async def main() -> None:
        client = abb.wrap_openai(
            openai.AsyncOpenAI(
                api_key="sk",
                base_url="http://mock/v1",
                max_retries=0,
                http_client=httpx2.AsyncClient(
                    transport=httpx2.MockTransport(lambda r: httpx2.Response(500, json={}))
                ),
            )
        )
        with abb.run("agent"):
            await client.chat.completions.create(model="gpt-4o", messages=[])

    with pytest.raises(openai.InternalServerError):
        asyncio.run(main())
    chat = by_kind(exporter.spans, "chat")[0]
    assert chat["status"] == "error"
    assert chat["end_time"] is not None

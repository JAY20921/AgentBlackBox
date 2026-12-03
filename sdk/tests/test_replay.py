"""Deterministic replay: cassettes, both modes, miss policies, recorded errors, adapters."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import anthropic
import httpx2
import pytest
from hypothesis import given
from hypothesis import strategies as st

import agentblackbox as abb
from agentblackbox import semconv as sc
from agentblackbox.cassette import (
    Cassette,
    CassetteEntry,
    args_digest,
    canonical_json,
    digest_of_key,
    entry_from_step,
    format_key,
)
from agentblackbox.replay import ReplaySession, call_entrypoint, raise_recorded
from agentblackbox.testing import ScriptedLLM, by_kind, capture_spans, root_of

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "calculator",
            "parameters": {"type": "object", "properties": {"expression": {"type": "string"}}},
        },
    }
]


@pytest.fixture(autouse=True)
def _reset_normalizers() -> Iterator[None]:
    yield
    abb.clear_normalizers()


class Calls:
    def __init__(self) -> None:
        self.tool = 0


def calculator_policy(offset: int = 0) -> Callable[[list[dict[str, Any]], dict[str, Any]], Any]:
    """Ask for the calculator, then answer with its result. ``offset`` changes the arithmetic."""

    def policy(messages: list[dict[str, Any]], request: dict[str, Any]) -> Any:
        last = messages[-1]
        if last["role"] == "tool":
            return f"The answer is {last['content']}."
        a, b = map(int, re.findall(r"\d+", last["content"]))
        return {
            "tool_calls": [{"name": "calculator", "arguments": {"expression": f"{a}*{b + offset}"}}]
        }

    return policy


def make_agent(client: Any, calls: Calls, model: str = "gpt-4o-mini") -> Callable[[str], str]:
    @abb.tool
    def calculator(expression: str) -> str:
        calls.tool += 1
        a, b = expression.split("*")
        return str(int(a) * int(b))

    @abb.trace(name="calc-agent")
    def agent(question: str) -> str:
        messages: list[Any] = [{"role": "user", "content": question}]
        for _ in range(4):
            resp = client.chat.completions.create(model=model, messages=messages, tools=TOOLS)
            msg = resp.choices[0].message
            if not msg.tool_calls:
                return str(msg.content)
            messages.append(msg.model_dump(exclude_none=True))
            for call in msg.tool_calls:
                result = calculator(**json.loads(call.function.arguments))
                messages.append({"role": "tool", "tool_call_id": call.id, "content": result})
        return ""

    return agent


def record(agent: Callable[..., Any], *args: Any) -> tuple[Cassette, list[dict[str, Any]]]:
    with capture_spans() as mem:
        agent(*args)
    return Cassette.from_spans(mem.spans, run_id="run-original"), list(mem.spans)


def recorded_calc() -> tuple[Cassette, Calls]:
    calls = Calls()
    llm = ScriptedLLM(calculator_policy())
    cassette, _ = record(
        make_agent(abb.wrap_openai(llm.openai_client()), calls), "What is 17 * 23?"
    )
    return cassette, calls


# ------------------------------------------------------------------ cache keys
def test_recorded_spans_carry_cache_keys(exporter: abb.InMemoryExporter) -> None:
    @abb.tool
    def echo(x: int) -> int:
        return x

    with abb.run("r"):
        echo(1)
        echo(1)
        echo(2)
    keys = [s["attributes"][sc.ABB_CACHE_KEY] for s in by_kind(exporter.spans, "execute_tool")]
    digest_one = args_digest("execute_tool", "echo", {"x": 1})
    assert keys[0] == format_key("execute_tool", "echo", digest_one, 0)
    assert keys[1] == format_key("execute_tool", "echo", digest_one, 1)
    assert keys[2].endswith(":0")
    assert digest_of_key(keys[2]) != digest_one
    assert digest_of_key("garbage") is None
    assert digest_of_key(None) is None


@given(st.dictionaries(st.text(max_size=8), st.integers() | st.text(max_size=8), max_size=6))
def test_digest_ignores_key_order(args: dict[str, Any]) -> None:
    reordered = dict(reversed(list(args.items())))
    assert args_digest("execute_tool", "t", args) == args_digest("execute_tool", "t", reordered)
    assert canonical_json(args) == canonical_json(reordered)


def test_digest_depends_on_args_name_and_chat_transport_keys() -> None:
    base = {"model": "m", "messages": [{"role": "user", "content": "hi"}]}
    assert args_digest("chat", "api", base) == args_digest(
        "chat", "api", {**base, "stream": True, "timeout": 3}
    )
    assert args_digest("chat", "api", base) != args_digest("chat", "api", {**base, "model": "n"})
    # The digest covers the arguments only; the tool name is its own part of the key.
    digest = args_digest("execute_tool", "a", {"x": 1})
    assert digest == args_digest("execute_tool", "b", {"x": 1})
    assert format_key("execute_tool", "a", digest, 0) != format_key("execute_tool", "b", digest, 0)


def test_normalizer_drops_volatile_arguments(exporter: abb.InMemoryExporter) -> None:
    seen: list[str] = []

    @abb.tool
    def lookup(query: str, now: str) -> str:
        seen.append(now)
        return f"result for {query}"

    @abb.normalizer("lookup")
    def _drop_now(args: Any) -> Any:
        return {k: v for k, v in args.items() if k != "now"}

    with abb.run("r"):
        lookup("q", now="t1")
    cassette = Cassette.from_spans(exporter.spans)
    with abb.replay(cassette) as session:
        assert lookup("q", now="t2") == "result for q"
    assert session.stats.hits == 1
    assert "t2" not in seen


# ------------------------------------------------------------------ full and tools mode
def test_full_replay_serves_llm_and_tools(exporter: abb.InMemoryExporter) -> None:
    cassette, calls = recorded_calc()
    assert [e.kind for e in cassette.entries] == ["chat", "execute_tool", "chat"]
    assert cassette.input == {"question": "What is 17 * 23?"}
    assert calls.tool == 1

    live = ScriptedLLM(calculator_policy())
    agent = make_agent(abb.wrap_openai(live.openai_client()), calls)
    with abb.replay(cassette, mode="full") as session:
        output = call_entrypoint(agent, cassette.input)

    assert output == "The answer is 391."
    assert live.calls == 0
    assert calls.tool == 1
    assert session.stats.as_dict()["hits"] == 3
    root = root_of(exporter.spans)
    assert root["trace_id"] == session.trace_id
    assert root["attributes"][sc.ABB_REPLAY_OF] == "run-original"
    assert root["attributes"][sc.ABB_REPLAY_MODE] == "full"
    assert "replay" in root["attributes"][sc.ABB_RUN_TAGS]
    sources = {
        s["attributes"].get(sc.ABB_REPLAY_SOURCE) for s in exporter.spans if s["parent_span_id"]
    }
    assert sources == {"cassette"}


def test_tools_mode_calls_the_llm_live(exporter: abb.InMemoryExporter) -> None:
    cassette, calls = recorded_calc()
    live = ScriptedLLM(calculator_policy())
    agent = make_agent(abb.wrap_openai(live.openai_client()), calls)
    with abb.replay(cassette, mode="tools") as session:
        assert agent("What is 17 * 23?") == "The answer is 391."
    assert live.calls == 2
    assert calls.tool == 1  # the tool came from the cassette
    assert session.stats.hits == 1


def test_changed_model_misses_in_full_mode_and_cannot_be_swallowed(
    exporter: abb.InMemoryExporter,
) -> None:
    cassette, calls = recorded_calc()
    agent = make_agent(
        abb.wrap_openai(ScriptedLLM(calculator_policy()).openai_client()), calls, "gpt-4o"
    )

    def swallowing_agent(question: str) -> str:
        try:
            return agent(question)
        except Exception:  # an agent's catch-all must not hide a strict miss
            return "swallowed"

    with abb.replay(cassette, mode="full") as session, pytest.raises(abb.CassetteMiss) as info:
        swallowing_agent("What is 17 * 23?")
    assert info.value.kind == "chat"
    assert info.value.occurrence == 0
    assert session.stats.misses == 1
    root = root_of(exporter.spans)
    assert root["status"] == "error"
    assert root["error"]["type"] == "CassetteMiss"


def test_changed_tool_args_miss_in_tools_mode(exporter: abb.InMemoryExporter) -> None:
    cassette, calls = recorded_calc()
    agent = make_agent(abb.wrap_openai(ScriptedLLM(calculator_policy(1)).openai_client()), calls)
    with abb.replay(cassette, mode="tools"), pytest.raises(abb.CassetteMiss) as info:
        agent("What is 17 * 23?")
    assert info.value.kind == "execute_tool"
    assert info.value.name == "calculator"


def test_error_policy_raises_a_catchable_error(exporter: abb.InMemoryExporter) -> None:
    cassette, calls = recorded_calc()
    agent = make_agent(abb.wrap_openai(ScriptedLLM(calculator_policy(1)).openai_client()), calls)
    with abb.replay(cassette, on_miss="error"), pytest.raises(abb.CassetteMissError):
        agent("What is 17 * 23?")


def test_live_policy_runs_the_real_call(exporter: abb.InMemoryExporter) -> None:
    cassette, calls = recorded_calc()
    agent = make_agent(abb.wrap_openai(ScriptedLLM(calculator_policy(1)).openai_client()), calls)
    with abb.replay(cassette, on_miss="live") as session:
        assert agent("What is 17 * 23?") == "The answer is 408."
    assert calls.tool == 2
    assert session.stats.live == 1
    tool = by_kind(exporter.spans, "execute_tool")[-1]
    assert tool["attributes"][sc.ABB_REPLAY_SOURCE] == "live"


def test_session_validates_options() -> None:
    with pytest.raises(ValueError, match="mode"):
        ReplaySession(Cassette(), mode="nope")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="on_miss"):
        ReplaySession(Cassette(), on_miss="nope")  # type: ignore[arg-type]


def test_only_the_first_run_is_the_replay_run(exporter: abb.InMemoryExporter) -> None:
    with abb.replay(Cassette(run_id="r0"), on_miss="live") as session:
        with abb.run("first") as first:
            pass
        with abb.run("second"):
            pass
    assert session.trace_id == first.trace_id
    roots = [s for s in exporter.spans if s["parent_span_id"] is None]
    assert [sc.ABB_REPLAY_OF in r["attributes"] for r in roots] == [True, False]


def test_tools_are_served_even_outside_a_run(exporter: abb.InMemoryExporter) -> None:
    @abb.tool
    def add(a: int, b: int) -> int:
        raise AssertionError("must not run")

    cassette = Cassette(
        entries=[
            CassetteEntry(
                seq=1, kind="execute_tool", name="add", request={"a": 1, "b": 2}, response=3
            )
        ]
    )
    with abb.replay(cassette) as session:
        assert add(1, 2) == 3
    assert session.trace_id is None
    assert exporter.spans == []


# ------------------------------------------------------------------ recorded errors
class CustomToolError(Exception):
    pass


def test_recorded_tool_errors_are_raised_again(exporter: abb.InMemoryExporter) -> None:
    @abb.tool
    def divide(a: int, b: int) -> float:
        return a / b

    @abb.tool
    def custom() -> None:
        raise CustomToolError("boom")

    with abb.run("r"):
        with pytest.raises(ZeroDivisionError):
            divide(1, 0)
        with pytest.raises(CustomToolError):
            custom()
    cassette = Cassette.from_spans(exporter.spans)
    assert cassette.entries[0].error is not None
    with abb.replay(cassette):
        with pytest.raises(ZeroDivisionError, match="division by zero"):
            divide(1, 0)
        with pytest.raises(CustomToolError, match="boom"):
            custom()


def test_unknown_error_types_become_recorded_errors() -> None:
    with pytest.raises(abb.RecordedError, match="WeirdError: odd") as info:
        raise_recorded({"type": "WeirdError", "module": "not.imported.module", "message": "odd"})
    assert info.value.type_name == "WeirdError"
    with pytest.raises(abb.RecordedError):
        raise_recorded({"type": "UnicodeDecodeError", "message": "needs 5 args"})
    with pytest.raises(abb.RecordedError):
        raise_recorded({"type": "print", "message": "not an exception"})
    with pytest.raises(ValueError, match="bad"):
        raise_recorded({"type": "ValueError", "message": "bad"})


# ------------------------------------------------------------------ adapters in full mode
def test_full_replay_of_streaming_and_async_openai(exporter: abb.InMemoryExporter) -> None:
    llm = ScriptedLLM(lambda messages, request: "streamed reply")

    async def agent(client: Any) -> str:
        with abb.run("async-agent"):
            plain = await client.chat.completions.create(
                model="m", messages=[{"role": "user", "content": "a"}]
            )
            stream = await client.chat.completions.create(
                model="m", messages=[{"role": "user", "content": "b"}], stream=True
            )
            parts = [c.choices[0].delta.content or "" async for c in stream]
            return f"{plain.choices[0].message.content}|{''.join(parts)}"

    with capture_spans() as mem:
        recorded = asyncio.run(agent(abb.wrap_openai(llm.openai_client(async_client=True))))
    cassette = Cassette.from_spans(mem.spans)
    assert recorded == "streamed reply|streamed reply"

    replay_llm = ScriptedLLM(lambda messages, request: "different")
    with abb.replay(cassette, mode="full"):
        replayed = asyncio.run(agent(abb.wrap_openai(replay_llm.openai_client(async_client=True))))
    assert replayed == recorded
    assert replay_llm.calls == 0
    outputs = [c["attributes"][sc.GEN_AI_OUTPUT_MESSAGES] for c in by_kind(exporter.spans, "chat")]
    assert all(o[0]["parts"] == [{"type": "text", "content": "streamed reply"}] for o in outputs)

    # A sync client streaming from the same cassette.
    with abb.replay(cassette, mode="full"), abb.run("sync"):
        client = abb.wrap_openai(replay_llm.openai_client())
        client.chat.completions.create(model="m", messages=[{"role": "user", "content": "a"}])
        stream = client.chat.completions.create(
            model="m", messages=[{"role": "user", "content": "b"}], stream=True
        )
        with stream:
            assert "".join(c.choices[0].delta.content or "" for c in stream) == "streamed reply"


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


def anthropic_client(handler: Callable[[httpx2.Request], httpx2.Response]) -> anthropic.Anthropic:
    return anthropic.Anthropic(
        api_key="sk-ant",
        base_url="http://mock",
        http_client=httpx2.Client(transport=httpx2.MockTransport(handler)),
        max_retries=0,
    )


def test_full_replay_of_anthropic_messages_and_streams(exporter: abb.InMemoryExporter) -> None:
    def failing(request: httpx2.Request) -> httpx2.Response:
        raise AssertionError("the provider must not be called during a full replay")

    recording = abb.wrap_anthropic(
        anthropic_client(lambda r: httpx2.Response(200, json=ANTHROPIC_MESSAGE))
    )
    with capture_spans() as mem, abb.run("claude"):
        recording.messages.create(model="claude-sonnet-4-5", max_tokens=10, messages=[])
    cassette = Cassette.from_spans(mem.spans)
    assert cassette.entries[0].name == "anthropic.messages"

    client = abb.wrap_anthropic(anthropic_client(failing))
    with abb.replay(cassette, mode="full"), abb.run("claude"):
        message = client.messages.create(model="claude-sonnet-4-5", max_tokens=10, messages=[])
        assert message.content[1].type == "tool_use"
    # The same recording served as a stream (stream=True is not part of the key).
    with abb.replay(cassette, mode="full"), abb.run("claude"):
        events = list(
            client.messages.create(
                model="claude-sonnet-4-5", max_tokens=10, messages=[], stream=True
            )
        )
    assert next(e.type for e in events) == "message_start"
    assert events[-1].type == "message_stop"
    streamed = by_kind(exporter.spans, "chat")[-1]["attributes"]
    assert streamed[sc.GEN_AI_OUTPUT_MESSAGES][0]["parts"] == [
        {"type": "text", "content": "Let me check."},
        {"type": "tool_call", "id": "tu_1", "name": "search", "arguments": {"q": "paris"}},
    ]
    assert streamed[sc.GEN_AI_USAGE_OUTPUT_TOKENS] == 9


def test_recorded_llm_errors_are_raised_again(exporter: abb.InMemoryExporter) -> None:
    cassette = Cassette(
        entries=[
            CassetteEntry(
                seq=1,
                kind="chat",
                name="openai.chat.completions",
                request={"model": "m", "messages": []},
                error={"type": "TimeoutError", "module": "builtins", "message": "slow"},
            )
        ]
    )
    client = abb.wrap_openai(ScriptedLLM(lambda m, r: "x").openai_client())
    with abb.replay(cassette, mode="full"), abb.run("r"), pytest.raises(TimeoutError):
        client.chat.completions.create(model="m", messages=[])
    assert by_kind(exporter.spans, "chat")[0]["error"]["type"] == "TimeoutError"


# ------------------------------------------------------------------ cassette format and helpers
def test_cassette_round_trip(tmp_path: Path) -> None:
    cassette, _ = recorded_calc()
    path = tmp_path / "c.json"
    cassette.save(path)
    loaded = Cassette.load(path)
    assert loaded == cassette
    assert Cassette.from_dict(cassette.to_dict()) == cassette
    with pytest.raises(ValueError, match="newer"):
        Cassette.from_dict({"version": 99})


def test_entry_from_step_skips_unservable_steps() -> None:
    assert entry_from_step(seq=1, kind="custom", attributes={}) is None
    assert entry_from_step(seq=1, kind="chat", attributes={}) is None
    assert entry_from_step(seq=1, kind="execute_tool", attributes={}) is None
    entry = entry_from_step(
        seq=2,
        kind="chat",
        attributes={sc.ABB_LLM_REQUEST: {"model": "c"}, sc.GEN_AI_PROVIDER_NAME: "anthropic"},
    )
    assert entry is not None
    assert entry.name == "anthropic.messages"


def test_now_and_random_are_replayed(exporter: abb.InMemoryExporter) -> None:
    with abb.run("r"):
        recorded = (abb.now(), abb.random())
    cassette = Cassette.from_spans(exporter.spans)
    with abb.replay(cassette), abb.run("r"):
        assert (abb.now(), abb.random()) == recorded
    assert recorded[0].tzinfo is not None
    assert 0 <= recorded[1] < 1


def test_call_entrypoint_binds_inputs() -> None:
    def kw(question: str) -> str:
        return question

    def positional(payload: Any) -> Any:
        return payload

    def no_args() -> str:
        return "none"

    async def coro(question: str) -> str:
        return question.upper()

    assert call_entrypoint(kw, {"question": "q"}) == "q"
    assert call_entrypoint(positional, {"other": 1}) == {"other": 1}
    assert call_entrypoint(positional, "text") == "text"
    assert call_entrypoint(no_args, None) == "none"
    assert call_entrypoint(positional, None) is None
    assert call_entrypoint(coro, {"question": "q"}) == "Q"

from __future__ import annotations

import asyncio
import threading
from typing import Any

import pytest

import agentblackbox as abb
from agentblackbox import semconv as sc
from agentblackbox.testing import by_kind, root_of


def test_run_with_steps_records_tree_and_sequence(exporter: abb.InMemoryExporter) -> None:
    with abb.run("my-agent", input={"q": "hi"}, tags=["demo"], metadata={"user": "u1"}) as r:
        with abb.step("plan", input="think") as s:
            s.set_output("plan-ok")
        with abb.step("act", kind=abb.Kind.CUSTOM):
            pass
        r.set_output("done")
        r.set_outcome("pass", "matched expected answer")
        trace_id = r.trace_id

    spans = exporter.spans
    assert len(spans) == 3
    root = root_of(spans)
    assert root["kind"] == "invoke_agent"
    assert root["name"] == "my-agent"
    assert root["trace_id"] == trace_id
    assert root["status"] == "ok"
    attrs = root["attributes"]
    assert attrs[sc.ABB_INPUT] == {"q": "hi"}
    assert attrs[sc.ABB_OUTPUT] == "done"
    assert attrs[sc.ABB_RUN_TAGS] == ["demo"]
    assert attrs[sc.ABB_RUN_METADATA] == {"user": "u1"}
    assert attrs[sc.ABB_RUN_OUTCOME] == "pass"
    assert attrs[sc.ABB_RUN_OUTCOME_REASON] == "matched expected answer"
    assert attrs[sc.GEN_AI_OPERATION_NAME] == "invoke_agent"
    assert attrs[sc.ABB_SEQ] == 0

    children = sorted(
        (s for s in spans if s is not root), key=lambda s: s["attributes"][sc.ABB_SEQ]
    )
    assert [c["name"] for c in children] == ["plan", "act"]
    assert [c["attributes"][sc.ABB_SEQ] for c in children] == [1, 2]
    assert all(c["parent_span_id"] == root["span_id"] for c in children)
    assert all(c["trace_id"] == trace_id for c in children)
    assert children[0]["attributes"][sc.ABB_OUTPUT] == "plan-ok"
    # Children end (and are exported) before the root.
    assert spans[-1]["span_id"] == root["span_id"]


def test_exception_marks_span_and_run_as_error(exporter: abb.InMemoryExporter) -> None:
    with pytest.raises(ValueError, match="boom"), abb.run("agent"), abb.step("bad"):
        raise ValueError("boom")

    spans = exporter.spans
    assert {s["status"] for s in spans} == {"error"}
    step = next(s for s in spans if s["name"] == "bad")
    assert step["error"]["type"] == "ValueError"
    assert step["error"]["message"] == "boom"
    assert "Traceback" in step["error"]["stacktrace"]
    assert step["attributes"][sc.ERROR_TYPE] == "ValueError"


def test_steps_outside_a_run_are_noops(exporter: abb.InMemoryExporter) -> None:
    with abb.step("orphan") as s:
        s.set_output("x")
        assert not s.recording
    assert exporter.spans == []


def test_nested_run_becomes_sub_agent_step(exporter: abb.InMemoryExporter) -> None:
    with abb.run("outer"), abb.run("inner", input="sub"):
        pass
    spans = exporter.spans
    assert len({s["trace_id"] for s in spans}) == 1
    inner = next(s for s in spans if s["name"] == "inner")
    assert inner["kind"] == "invoke_agent"
    assert inner["parent_span_id"] == root_of(spans)["span_id"]


def test_trace_decorator_starts_run_then_nests(exporter: abb.InMemoryExporter) -> None:
    @abb.trace
    def inner(x: int) -> int:
        return x * 2

    @abb.trace(name="outer-agent")
    def outer(x: int, *, scale: int = 1) -> int:
        return inner(x) * scale

    assert outer(3, scale=2) == 12
    spans = exporter.spans
    root = root_of(spans)
    assert root["name"] == "outer-agent"
    assert root["attributes"][sc.ABB_INPUT] == {"x": 3, "scale": 2}
    assert root["attributes"][sc.ABB_OUTPUT] == 12
    child = next(s for s in spans if s is not root)
    assert child["kind"] == "custom"
    assert child["name"].endswith("inner")
    assert child["attributes"][sc.ABB_OUTPUT] == 6


def test_tool_decorator_records_arguments_and_result(exporter: abb.InMemoryExporter) -> None:
    class Calculator:
        @abb.tool(name="calc")
        def add(self, a: int, b: int) -> int:
            return a + b

    @abb.tool
    def fails(q: str) -> str:
        raise RuntimeError(f"no results for {q}")

    with abb.run("agent"):
        assert Calculator().add(2, b=3) == 5
        with pytest.raises(RuntimeError):
            fails("x")

    tools = by_kind(exporter.spans, "execute_tool")
    assert len(tools) == 2
    calc = next(t for t in tools if t["attributes"][sc.GEN_AI_TOOL_NAME] == "calc")
    assert calc["name"] == "execute_tool calc"
    assert calc["attributes"][sc.GEN_AI_TOOL_CALL_ARGUMENTS] == {"a": 2, "b": 3}
    assert calc["attributes"][sc.GEN_AI_TOOL_CALL_RESULT] == 5
    assert calc["attributes"][sc.GEN_AI_OPERATION_NAME] == "execute_tool"
    failed = next(t for t in tools if t is not calc)
    assert failed["status"] == "error"
    assert failed["error"]["message"] == "no results for x"


def test_tool_outside_run_still_works(exporter: abb.InMemoryExporter) -> None:
    @abb.tool
    def double(x: int) -> int:
        return 2 * x

    assert double(4) == 8
    assert exporter.spans == []


def test_async_functions_and_concurrent_tasks(exporter: abb.InMemoryExporter) -> None:
    @abb.tool
    async def fetch(i: int) -> int:
        await asyncio.sleep(0.001)
        return i

    @abb.trace
    async def agent() -> list[int]:
        return list(await asyncio.gather(*(fetch(i) for i in range(5))))

    assert asyncio.run(agent()) == [0, 1, 2, 3, 4]
    spans = exporter.spans
    root = root_of(spans)
    tools = by_kind(spans, "execute_tool")
    assert len(tools) == 5
    assert all(t["parent_span_id"] == root["span_id"] for t in tools)
    seqs = sorted(t["attributes"][sc.ABB_SEQ] for t in tools)
    assert seqs == [1, 2, 3, 4, 5]


def test_two_runs_in_threads_are_independent(exporter: abb.InMemoryExporter) -> None:
    def work(name: str) -> None:
        with abb.run(name), abb.step("s"):
            pass

    threads = [threading.Thread(target=work, args=(f"r{i}",)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    spans = exporter.spans
    assert len({s["trace_id"] for s in spans}) == 4
    for trace_id in {s["trace_id"] for s in spans}:
        run_spans = [s for s in spans if s["trace_id"] == trace_id]
        assert len(run_spans) == 2


def test_large_values_are_truncated(exporter: abb.InMemoryExporter) -> None:
    abb.configure(exporter=exporter, max_field_chars=10)
    with abb.run("agent", input="x" * 100):
        pass
    value = exporter.spans[0]["attributes"][sc.ABB_INPUT]
    assert value.startswith("x" * 10)
    assert "truncated 90 chars" in value


def test_disabled_config_exports_nothing(exporter: abb.InMemoryExporter) -> None:
    abb.configure(exporter=exporter, enabled=False)
    with abb.run("agent"):
        pass
    assert exporter.spans == []


def test_run_handle_helpers(exporter: abb.InMemoryExporter) -> None:
    with abb.run("agent", tags=["a"]) as r:
        r.add_tags("b", "a")
        r.set_metadata("k", 1)
        with pytest.raises(ValueError, match="outcome"):
            r.set_outcome("maybe")  # type: ignore[arg-type]
    attrs: dict[str, Any] = exporter.spans[0]["attributes"]
    assert attrs[sc.ABB_RUN_TAGS] == ["a", "b"]
    assert attrs[sc.ABB_RUN_METADATA] == {"k": 1}


def test_span_end_is_idempotent(exporter: abb.InMemoryExporter) -> None:
    root = abb.start_run("manual")
    child = abb.start_span("child", parent=root)
    child.end()
    child.end()
    root.end()
    assert len(exporter.spans) == 2
    assert abb.current_span() is None
    assert abb.current_trace_id() is None

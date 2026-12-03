"""Divergence alignment on hand-built step sequences (pure logic, no database)."""

from __future__ import annotations

from typing import Any

import pytest

from abb_server.services.divergence import StepView, chat_content, compute_divergence, similarity


def chat(
    seq: int, text: str = "", calls: list[tuple[str, dict[str, Any]]] | None = None, **kw: Any
) -> StepView:
    parts: list[dict[str, Any]] = [{"type": "text", "content": text}] if text else []
    parts += [
        {"type": "tool_call", "id": f"id{seq}", "name": n, "arguments": a} for n, a in calls or []
    ]
    return StepView(
        seq=seq,
        kind="chat",
        name=kw.pop("name", "chat gpt-4o-mini"),
        output=[{"role": "assistant", "parts": parts}],
        **kw,
    )


def tool(seq: int, name: str, args: dict[str, Any], result: Any = "ok", **kw: Any) -> StepView:
    return StepView(seq=seq, kind="execute_tool", name=name, input=args, output=result, **kw)


ORIGINAL = [
    chat(1, calls=[("search", {"q": "paris"})]),
    tool(2, "search", {"q": "paris"}, ["Paris is the capital"]),
    chat(3, "Paris."),
]


def test_identical_runs_do_not_diverge() -> None:
    result = compute_divergence(
        ORIGINAL, list(ORIGINAL), original_output="Paris.", replay_output="Paris."
    )
    assert not result.diverged
    assert result.kind is None
    assert [r["status"] for r in result.alignment] == ["match"] * 3
    assert result.summary["matched"] == 3
    assert result.summary["output_similarity"] == 1.0


def test_changed_model_still_aligns_llm_calls() -> None:
    replay = [chat(1, calls=[("search", {"q": "paris"})], name="chat gpt-4o"), *ORIGINAL[1:]]
    assert not compute_divergence(ORIGINAL, replay).diverged


def test_different_response_is_the_first_divergence() -> None:
    replay = [
        chat(1, calls=[("search", {"q": "lyon"})]),
        tool(2, "search", {"q": "lyon"}, ["Lyon"]),
        chat(3, "Lyon."),
    ]
    result = compute_divergence(ORIGINAL, replay, original_output="Paris.", replay_output="Lyon.")
    assert result.diverged
    assert (result.kind, result.first_seq, result.first_index) == ("different_response", 1, 0)
    first = result.alignment[0]
    assert first["detail"] == "tool calls differ"
    assert 0 < first["similarity"] < 1
    assert result.alignment[1]["kind"] == "different_args"
    assert result.summary["different"] == 3
    assert result.summary["output_match"] is False


def test_different_tool_and_extra_and_missing_steps() -> None:
    replay = [chat(1, calls=[("search", {"q": "paris"})]), tool(2, "lookup", {"q": "paris"})]
    result = compute_divergence(ORIGINAL, replay)
    assert result.kind == "different_tool"
    assert result.first_seq == 2
    assert result.alignment[1]["detail"] == "search → lookup"
    assert result.alignment[-1] == {**result.alignment[-1], "status": "missing", "original_seq": 3}

    longer = [*ORIGINAL, tool(4, "search", {"q": "again"})]
    extra = compute_divergence(ORIGINAL, longer)
    assert (extra.kind, extra.first_seq) == ("extra_step", 4)
    assert extra.alignment[-1]["replay_seq"] == 4
    assert extra.alignment[-1]["original_seq"] is None


def test_replay_that_stops_early_misses_steps() -> None:
    result = compute_divergence(ORIGINAL, ORIGINAL[:1])
    assert (result.kind, result.first_seq) == ("missing_step", 2)
    assert result.summary["missing"] == 2


def test_status_result_and_cassette_miss_differences() -> None:
    failed = [
        *ORIGINAL[:1],
        tool(2, "search", {"q": "paris"}, None, error_type="TimeoutError"),
        ORIGINAL[2],
    ]
    status = compute_divergence(ORIGINAL, failed)
    assert status.kind == "different_status"
    assert status.alignment[1]["detail"] == "original: ok, replay: TimeoutError"

    other_result = [*ORIGINAL[:1], tool(2, "search", {"q": "paris"}, ["Lyon"]), ORIGINAL[2]]
    assert compute_divergence(ORIGINAL, other_result).kind == "different_result"

    miss = [
        StepView(seq=1, kind="chat", name="chat gpt-4o", output=None, error_type="CassetteMiss")
    ]
    result = compute_divergence(ORIGINAL, miss)
    assert (result.kind, result.first_seq) == ("cassette_miss", 1)

    tool_miss = [
        ORIGINAL[0],
        StepView(seq=2, kind="execute_tool", name="calc", error_type="CassetteMiss"),
    ]
    assert compute_divergence(ORIGINAL, tool_miss).kind == "cassette_miss"


def test_cache_key_digests_take_precedence_over_raw_arguments() -> None:
    a = [tool(1, "search", {"q": "x", "now": 1}, cache_key="execute_tool:search:abc:0")]
    b = [tool(1, "search", {"q": "x", "now": 2}, cache_key="execute_tool:search:abc:0")]
    assert not compute_divergence(a, b).diverged
    c = [tool(1, "search", {"q": "x", "now": 2}, cache_key="execute_tool:search:def:0")]
    assert compute_divergence(a, c).kind == "different_args"


def test_only_final_output_differs() -> None:
    result = compute_divergence(
        ORIGINAL, ORIGINAL, original_output={"a": 1}, replay_output={"a": 2}
    )
    assert result.diverged
    assert (result.kind, result.first_seq) == ("different_final_output", None)


def test_agent_and_custom_steps() -> None:
    agent = StepView(seq=5, kind="invoke_agent", name="sub")
    custom = StepView(seq=6, kind="custom", name="plan")
    assert compute_divergence([agent, custom], [custom]).diverged is False
    assert (
        compute_divergence(
            [custom], [StepView(seq=6, kind="custom", name="plan", error_type="X")]
        ).kind
        == "different_status"
    )
    assert compute_divergence([custom], [chat(6, "hi")]).kind == "different_step"


@pytest.mark.parametrize(
    ("output", "expected"),
    [
        (None, ("", [])),
        ("not a list", ("", [])),
        ([{"parts": [{"type": "text", "content": "a"}, "junk", {"type": "image"}]}], ("a", [])),
        (
            [{"parts": [{"type": "tool_call", "name": "f", "arguments": {"b": 1, "a": 2}}]}],
            ("", [("f", '{"a":2,"b":1}')]),
        ),
    ],
)
def test_chat_content(output: Any, expected: tuple[str, list[tuple[str, str]]]) -> None:
    assert chat_content(output) == expected


def test_similarity() -> None:
    assert similarity("abc", "abc") == 1.0
    assert similarity("abc", "xyz") == 0.0
    assert 0 < similarity("hello world", "hello there") < 1

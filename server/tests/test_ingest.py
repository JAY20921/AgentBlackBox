"""Ingest: SDK-produced spans posted to /v1/traces, end to end."""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest
from httpx import AsyncClient

import agentblackbox as abb
from abb_test_helpers import BOOTSTRAP_KEY, TestProject
from agentblackbox import semconv as sc
from agentblackbox.llm import finish_chat_span, start_chat_span
from agentblackbox.testing import capture_spans


def record_agent_run(*, fail_tool: bool = False) -> dict[str, Any]:
    """A realistic run: one LLM call that requests a tool, the tool call, a final LLM call."""

    @abb.tool
    def search(query: str) -> list[str]:
        if fail_tool:
            raise TimeoutError("search backend timed out")
        return [f"result for {query}"]

    def llm(text: str, tokens: tuple[int, int]) -> None:
        span = start_chat_span(
            provider="openai",
            model="gpt-4o-mini",
            request={"model": "gpt-4o-mini", "temperature": 0.0},
            input_messages=[{"role": "user", "parts": [{"type": "text", "content": text}]}],
        )
        with abb.use_span(span):
            finish_chat_span(
                span,
                response={"id": "resp", "choices": []},
                output_messages=[
                    {
                        "role": "assistant",
                        "parts": [{"type": "text", "content": "ok"}],
                        "finish_reason": "stop",
                    }
                ],
                input_tokens=tokens[0],
                output_tokens=tokens[1],
                response_model="gpt-4o-mini-2024-07-18",
                response_id="resp",
            )

    with capture_spans() as mem:
        try:
            with abb.run(
                "research-agent", input={"question": "capital of France?"}, tags=["demo"]
            ) as r:
                llm("capital of France?", (1000, 200))
                search("capital of France")
                llm("summarize", (2000, 100))
                r.set_output("Paris")
                r.set_outcome("pass", "answer matched")
        except TimeoutError:
            pass
    return mem.batch()


async def post(client: AsyncClient, project: TestProject, batch: dict[str, Any]) -> dict[str, Any]:
    resp = await client.post("/v1/traces", json=batch, headers=project.auth)
    assert resp.status_code == 202, resp.text
    body: dict[str, Any] = resp.json()
    return body


async def test_sdk_run_round_trip(client: AsyncClient, project: TestProject) -> None:
    batch = record_agent_run()
    result = await post(client, project, batch)
    assert result["accepted"] == 4
    assert result["duplicates"] == 0
    (run_id,) = result["run_ids"]

    run = (await client.get(f"/v1/runs/{run_id}")).json()
    assert run["name"] == "research-agent"
    assert run["status"] == "ok"
    assert run["outcome"] == "pass"
    assert run["outcome_source"] == "assertion"
    assert run["outcome_reason"] == "answer matched"
    assert run["input"] == {"question": "capital of France?"}
    assert run["output"] == "Paris"
    assert run["tags"] == ["demo"]
    assert run["step_count"] == 3
    assert run["input_tokens"] == 3000
    assert run["output_tokens"] == 300
    assert run["model_primary"] == "gpt-4o-mini-2024-07-18"
    # gpt-4o-mini: $0.15 / $0.60 per 1M tokens
    assert run["cost_usd"] == pytest.approx((3000 * 0.15 + 300 * 0.60) / 1e6)
    assert run["latency_ms"] is not None

    steps = run["steps"]
    assert [s["seq"] for s in steps] == [0, 1, 2, 3]
    assert [s["kind"] for s in steps] == ["invoke_agent", "chat", "execute_tool", "chat"]
    root, chat, tool, _ = steps
    assert root["parent_span_id"] is None
    assert all(s["parent_span_id"] == root["span_id"] for s in steps[1:])
    assert chat["model"] == "gpt-4o-mini-2024-07-18"
    assert chat["provider"] == "openai"
    assert chat["params"] == {"temperature": 0.0}
    assert chat["input"][0]["parts"][0]["content"] == "capital of France?"
    assert chat["output"][0]["finish_reason"] == "stop"
    assert chat["input_tokens"] == 1000
    # Raw provider payloads are stored for replay but not returned to the UI.
    assert sc.ABB_LLM_REQUEST not in chat["attributes"]
    assert sc.ABB_LLM_RESPONSE not in chat["attributes"]
    assert tool["name"] == "execute_tool search"
    assert tool["input"] == {"query": "capital of France"}
    assert tool["output"] == ["result for capital of France"]


async def test_ingest_is_idempotent(client: AsyncClient, project: TestProject) -> None:
    batch = record_agent_run()
    first = await post(client, project, batch)
    second = await post(client, project, batch)
    assert second == {"accepted": 0, "duplicates": 4, "run_ids": first["run_ids"]}

    # Duplicate span ids inside one batch are also ignored.
    doubled = {"resource": batch["resource"], "spans": batch["spans"] + batch["spans"]}
    third = await post(client, project, doubled)
    assert third["accepted"] == 0
    assert third["duplicates"] == 8

    run = (await client.get(f"/v1/runs/{first['run_ids'][0]}")).json()
    assert run["input_tokens"] == 3000
    assert len(run["steps"]) == 4


async def test_out_of_order_spans_complete_the_run(
    client: AsyncClient, project: TestProject
) -> None:
    spans = record_agent_run()["spans"]
    root = next(s for s in spans if s["parent_span_id"] is None)
    children = [s for s in spans if s is not root]

    result = await post(client, project, {"spans": children})
    run_id = result["run_ids"][0]
    partial = (await client.get(f"/v1/runs/{run_id}")).json()
    assert partial["status"] == "running"
    assert partial["name"] is None
    assert partial["step_count"] == 3

    await post(client, project, {"spans": [root]})
    complete = (await client.get(f"/v1/runs/{run_id}")).json()
    assert complete["status"] == "ok"
    assert complete["name"] == "research-agent"
    assert complete["step_count"] == 3
    assert complete["input_tokens"] == 3000


async def test_error_run(client: AsyncClient, project: TestProject) -> None:
    result = await post(client, project, record_agent_run(fail_tool=True))
    run = (await client.get(f"/v1/runs/{result['run_ids'][0]}")).json()
    assert run["status"] == "error"
    assert run["outcome"] == "unknown"
    tool = next(s for s in run["steps"] if s["kind"] == "execute_tool")
    assert tool["error"]["type"] == "TimeoutError"
    assert tool["error"]["message"] == "search backend timed out"


async def test_foreign_spans_without_seq_are_ordered_by_start(
    client: AsyncClient, project: TestProject
) -> None:
    t0 = dt.datetime(2026, 1, 1, tzinfo=dt.UTC)

    def span(
        span_id: str, parent: str | None, offset_s: int, kind: str = "custom"
    ) -> dict[str, Any]:
        return {
            "trace_id": "foreign-trace-1",
            "span_id": span_id,
            "parent_span_id": parent,
            "name": span_id,
            "kind": kind,
            "start_time": (t0 + dt.timedelta(seconds=offset_s)).isoformat(),
            "end_time": (t0 + dt.timedelta(seconds=offset_s + 1)).isoformat(),
            "status": "ok",
            "attributes": {
                sc.GEN_AI_REQUEST_MODEL: "claude-sonnet-4-5",
                sc.GEN_AI_USAGE_INPUT_TOKENS: 10,
            }
            if kind == "chat"
            else {},
        }

    batch = {
        "spans": [
            span("c2", "root", 5),
            span("c1", "root", 2, kind="chat"),
            span("root", None, 0, kind="weird-kind"),
        ]
    }
    run_id = (await post(client, project, batch))["run_ids"][0]
    run = (await client.get(f"/v1/runs/{run_id}")).json()
    assert [s["span_id"] for s in run["steps"]] == ["root", "c1", "c2"]
    assert run["steps"][0]["kind"] == "custom"  # unknown kinds are normalized
    assert run["steps"][1]["cost_usd"] == pytest.approx(10 * 3.0 / 1e6)
    assert run["started_at"].startswith("2026-01-01T00:00:00")


async def test_auth_is_required(client: AsyncClient, project: TestProject) -> None:
    batch = record_agent_run()
    assert (await client.post("/v1/traces", json=batch)).status_code == 401
    bad = {"Authorization": "Bearer abb_wrong"}
    assert (await client.post("/v1/traces", json=batch, headers=bad)).status_code == 401
    via_header = await client.post("/v1/traces", json=batch, headers={"X-API-Key": project.key})
    assert via_header.status_code == 202


async def test_bootstrap_key_targets_default_project(client: AsyncClient) -> None:
    resp = await client.post(
        "/v1/traces", json=record_agent_run(), headers={"Authorization": f"Bearer {BOOTSTRAP_KEY}"}
    )
    assert resp.status_code == 202
    run_id = resp.json()["run_ids"][0]
    run = (await client.get(f"/v1/runs/{run_id}")).json()
    projects = {p["slug"]: p["id"] for p in (await client.get("/v1/projects")).json()}
    assert run["project_id"] == projects["default"]


@pytest.mark.parametrize(
    "batch",
    [
        {"spans": []},
        {
            "spans": [
                {
                    "trace_id": "t",
                    "span_id": "bad id!",
                    "name": "x",
                    "start_time": "2026-01-01T00:00:00Z",
                }
            ]
        },
        {"spans": [{"trace_id": "t", "span_id": "s", "name": "x"}]},
    ],
)
async def test_invalid_batches_are_rejected(
    client: AsyncClient, project: TestProject, batch: dict[str, Any]
) -> None:
    resp = await client.post("/v1/traces", json=batch, headers=project.auth)
    assert resp.status_code == 422

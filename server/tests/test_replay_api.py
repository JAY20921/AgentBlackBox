"""Deterministic replay end to end: record -> replay job -> runner -> divergence report.

The runner side runs in-process with the real SDK (`abb.replay` + a scripted LLM), exactly as
`abb runner` would, while the server side goes through the HTTP API.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable
from typing import Any

from httpx import AsyncClient

import agentblackbox as abb
from abb_test_helpers import TestProject
from agentblackbox import semconv as sc
from agentblackbox.replay import ReplayStop, call_entrypoint
from agentblackbox.testing import ScriptedLLM, capture_spans

QUESTION = "What is 17 * 23?"
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "calculator",
            "parameters": {"type": "object", "properties": {"expression": {"type": "string"}}},
        },
    }
]


def policy(offset: int = 0) -> Callable[[list[dict[str, Any]], dict[str, Any]], Any]:
    """A fake model: asks for the calculator, then reports its result. ``offset`` = other model."""

    def answer(messages: list[dict[str, Any]], request: dict[str, Any]) -> Any:
        last = messages[-1]
        if last["role"] == "tool":
            return f"The answer is {last['content']}."
        a, b = map(int, re.findall(r"\d+", last["content"]))
        return {
            "tool_calls": [{"name": "calculator", "arguments": {"expression": f"{a}*{b + offset}"}}]
        }

    return answer


def make_agent(offset: int = 0, model: str = "gpt-4o-mini") -> Callable[..., str]:
    client = abb.wrap_openai(ScriptedLLM(policy(offset)).openai_client())

    @abb.tool
    def calculator(expression: str) -> str:
        a, b = expression.split("*")
        return str(int(a) * int(b))

    @abb.trace(name="calc-agent")
    def agent(question: str) -> str:
        messages: list[Any] = [{"role": "user", "content": question}]
        for _ in range(4):
            msg = (
                client.chat.completions.create(model=model, messages=messages, tools=TOOLS)
                .choices[0]
                .message
            )
            if not msg.tool_calls:
                return str(msg.content)
            messages.append(msg.model_dump(exclude_none=True))
            for call in msg.tool_calls:
                result = calculator(**json.loads(call.function.arguments))
                messages.append({"role": "tool", "tool_call_id": call.id, "content": result})
        return ""

    return agent


async def ingest(client: AsyncClient, project: TestProject, batch: dict[str, Any]) -> str:
    resp = await client.post("/v1/traces", json=batch, headers=project.auth)
    assert resp.status_code == 202, resp.text
    (run_id,) = resp.json()["run_ids"]
    return str(run_id)


async def record_original(client: AsyncClient, project: TestProject) -> str:
    with capture_spans() as mem:
        make_agent()(QUESTION)
    return await ingest(client, project, mem.batch())


def replay_in_process(
    cassette: dict[str, Any], agent: Callable[..., Any], *, mode: str, on_miss: str = "strict"
) -> tuple[dict[str, Any], dict[str, Any]]:
    """What `abb runner` does for one job: returns (job result, spans batch)."""
    stopped = None
    replay_options: dict[str, Any] = {"mode": mode, "on_miss": on_miss}
    with (
        capture_spans() as mem,
        abb.replay(abb.Cassette.from_dict(cassette), **replay_options) as session,
    ):
        try:
            call_entrypoint(agent, cassette["input"])
        except ReplayStop as exc:
            stopped = str(exc)
    result = {"replay_trace_id": session.trace_id, "stopped": stopped, **session.stats.as_dict()}
    return result, mem.batch()


async def run_replay_job(
    client: AsyncClient,
    project: TestProject,
    run_id: str,
    agent: Callable[..., Any],
    **options: str,
) -> dict[str, Any]:
    queued = await client.post(f"/v1/runs/{run_id}/replay", json=options)
    assert queued.status_code == 202, queued.text
    job = (
        await client.post("/v1/jobs/claim", json={"worker_id": "test"}, headers=project.auth)
    ).json()
    assert job["id"] == queued.json()["id"]
    cassette = (await client.get(f"/v1/runs/{run_id}/cassette")).json()
    result, batch = replay_in_process(
        cassette, agent, mode=job["payload"]["mode"], on_miss=job["payload"]["on_miss"]
    )
    await ingest(client, project, batch)
    done = await client.post(
        f"/v1/jobs/{job['id']}/complete", json={"result": result}, headers=project.auth
    )
    assert done.status_code == 200, done.text
    body: dict[str, Any] = done.json()
    return body


async def test_cassette_endpoint(client: AsyncClient, project: TestProject) -> None:
    run_id = await record_original(client, project)
    cassette = (await client.get(f"/v1/runs/{run_id}/cassette")).json()
    assert cassette["run_id"] == run_id
    assert cassette["input"] == {"question": QUESTION}
    assert cassette["output"] == "The answer is 391."
    assert [(e["seq"], e["kind"]) for e in cassette["entries"]] == [
        (1, "chat"),
        (2, "execute_tool"),
        (3, "chat"),
    ]
    first_chat, calc, _ = cassette["entries"]
    assert first_chat["name"] == "openai.chat.completions"
    assert first_chat["request"]["model"] == "gpt-4o-mini"
    assert first_chat["response"]["choices"][0]["finish_reason"] == "tool_calls"
    assert (calc["name"], calc["request"], calc["response"]) == (
        "calculator",
        {"expression": "17*23"},
        "391",
    )
    assert calc["cache_key"].startswith("execute_tool:calculator:")
    assert (await client.get(f"/v1/runs/{uuid.uuid4()}/cassette")).status_code == 404


async def test_unchanged_full_replay_does_not_diverge(
    client: AsyncClient, project: TestProject
) -> None:
    run_id = await record_original(client, project)
    job = await run_replay_job(client, project, run_id, make_agent(), mode="full")
    assert job["status"] == "done"
    assert job["result"]["hits"] == 3
    assert job["result"]["diverged"] is False
    replay_id = job["result"]["replay_run_id"]

    replay_run = (await client.get(f"/v1/runs/{replay_id}")).json()
    assert replay_run["replay_of"] == run_id
    assert "replay" in replay_run["tags"]
    assert replay_run["output"] == "The answer is 391."

    report = (await client.get(f"/v1/runs/{replay_id}/divergence")).json()
    assert report["diverged"] is False
    assert report["mode"] == "full"
    assert [r["status"] for r in report["alignment"]] == ["match", "match", "match"]
    assert report["summary"]["output_match"] is True
    assert (
        report["summary"]["original"]["step_count"]
        == report["summary"]["replay"]["step_count"]
        == 3
    )

    replays = (await client.get(f"/v1/runs/{run_id}/replays")).json()
    assert [i["run"]["id"] for i in replays["items"]] == [replay_id]
    assert replays["items"][0]["report"]["diverged"] is False
    assert [j["status"] for j in replays["jobs"]] == ["done"]


async def test_changed_model_reports_the_first_divergent_step(
    client: AsyncClient, project: TestProject
) -> None:
    run_id = await record_original(client, project)

    # tools mode: a different (live) model asks for different arithmetic at the first LLM call.
    job = await run_replay_job(
        client, project, run_id, make_agent(offset=1), mode="tools", on_miss="live"
    )
    assert job["result"]["diverged"] is True
    assert job["result"]["first_divergence_seq"] == 1
    report = (await client.get(f"/v1/runs/{job['result']['replay_run_id']}/divergence")).json()
    assert report["kind"] == "different_response"
    assert report["first_divergence_seq"] == 1
    assert [r["kind"] for r in report["alignment"]] == [
        "different_response",
        "different_args",
        "different_response",
    ]
    assert report["summary"]["output_match"] is False

    # full mode: the new model name changes the request, so the first LLM call is not in the
    # cassette and the strict policy stops the replay right there.
    job = await run_replay_job(client, project, run_id, make_agent(model="gpt-4o"), mode="full")
    assert "cassette miss" in job["result"]["stopped"]
    report = (await client.get(f"/v1/runs/{job['result']['replay_run_id']}/divergence")).json()
    assert (report["kind"], report["first_divergence_seq"]) == ("cassette_miss", 1)
    assert [r["status"] for r in report["alignment"]] == ["different", "missing", "missing"]
    assert report["summary"]["replay"]["status"] == "error"

    replays = (await client.get(f"/v1/runs/{run_id}/replays")).json()
    assert len(replays["items"]) == 2
    assert all(i["report"]["diverged"] for i in replays["items"])


async def test_divergence_is_computed_on_demand(client: AsyncClient, project: TestProject) -> None:
    run_id = await record_original(client, project)
    assert (await client.get(f"/v1/runs/{run_id}/divergence")).status_code == 404  # not a replay
    cassette = (await client.get(f"/v1/runs/{run_id}/cassette")).json()

    # A replay whose root span has not finished yet cannot be compared.
    _, batch = replay_in_process(cassette, make_agent(), mode="tools")
    root = next(s for s in batch["spans"] if s["parent_span_id"] is None)
    unfinished = await ingest(
        client, project, {"spans": [{**root, "end_time": None, "status": "unset"}]}
    )
    assert (await client.get(f"/v1/runs/{unfinished}")).json()["replay_of"] == run_id
    assert (await client.get(f"/v1/runs/{unfinished}/divergence")).status_code == 409

    # A finished replay recorded without a job (a local `abb.replay`): computed on first request.
    _, batch = replay_in_process(cassette, make_agent(), mode="tools")
    replay_id = await ingest(client, project, batch)
    report = await client.get(f"/v1/runs/{replay_id}/divergence")
    assert report.status_code == 200, report.text
    assert report.json()["diverged"] is False
    assert report.json()["mode"] == "tools"
    again = await client.get(f"/v1/runs/{replay_id}/divergence")
    assert again.json()["id"] == report.json()["id"]


async def test_replay_of_must_name_a_run_in_the_same_project(
    client: AsyncClient, project: TestProject
) -> None:
    for value in ("not-a-uuid", str(uuid.uuid4())):
        with capture_spans() as mem, abb.run("r") as r:
            r.span.set_attribute(sc.ABB_REPLAY_OF, value)
        run_id = await ingest(client, project, mem.batch())
        assert (await client.get(f"/v1/runs/{run_id}")).json()["replay_of"] is None


async def test_completing_a_replay_job_whose_run_never_arrived(
    client: AsyncClient, project: TestProject
) -> None:
    run_id = await record_original(client, project)
    await client.post(f"/v1/runs/{run_id}/replay", json={})
    job = (
        await client.post("/v1/jobs/claim", json={"worker_id": "w"}, headers=project.auth)
    ).json()
    done = await client.post(
        f"/v1/jobs/{job['id']}/complete",
        json={"result": {"replay_trace_id": "missing"}},
        headers=project.auth,
    )
    assert done.json()["status"] == "done"
    assert "replay_run_id" not in done.json()["result"]

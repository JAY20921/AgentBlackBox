"""`abb runner` against a fake job server (httpx MockTransport)."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import httpx
import pytest

import agentblackbox as abb
from agentblackbox import cli
from agentblackbox.cassette import Cassette
from agentblackbox.runner import Runner, RunnerAPI, load_entrypoint
from agentblackbox.testing import capture_spans


@abb.tool
def double(x: int) -> int:
    raise AssertionError("served from the cassette, never called")


@abb.trace(name="doubler")
def doubler(x: int) -> int:
    return double(x)


def untraced(x: int) -> int:
    return x


def recorded_cassette() -> dict[str, Any]:
    with capture_spans() as mem, abb.run("doubler", input={"x": 21}):
        with abb.step("setup"):
            pass
        span = abb.start_span("execute_tool double", abb.Kind.EXECUTE_TOOL)
        span.set_attribute("gen_ai.tool.name", "double")
        span.set_attribute("gen_ai.tool.call.arguments", {"x": 21})
        span.set_attribute("gen_ai.tool.call.result", 42)
        span.end()
    return Cassette.from_spans(mem.spans, run_id="run-1").to_dict()


class FakeServer:
    def __init__(self, jobs: list[dict[str, Any]], *, cassette_status: int = 200) -> None:
        self.jobs = jobs
        self.cassette_status = cassette_status
        self.completed: dict[str, dict[str, Any]] = {}
        self.failed: dict[str, dict[str, Any]] = {}
        self.auth: set[str] = set()

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.auth.add(request.headers.get("authorization", ""))
        path = request.url.path
        if path == "/v1/jobs/claim":
            body = json.loads(request.content)
            assert body["types"] == ["replay"]
            assert body["worker_id"]
            return httpx.Response(200, json=self.jobs.pop(0)) if self.jobs else httpx.Response(204)
        if path.endswith("/cassette"):
            if self.cassette_status != 200:
                return httpx.Response(self.cassette_status, json={"detail": "nope"})
            return httpx.Response(200, json=recorded_cassette())
        job_id = path.split("/")[3]
        if path.endswith("/complete"):
            self.completed[job_id] = json.loads(request.content)["result"]
        elif path.endswith("/fail"):
            self.failed[job_id] = json.loads(request.content)
        return httpx.Response(200, json={})


def runner_for(server: FakeServer, entrypoint: Any = doubler) -> Runner:
    api = RunnerAPI(
        "http://abb.test/",
        "abb_key",
        client=httpx.Client(transport=httpx.MockTransport(server.handle)),
    )
    return Runner(entrypoint, api, worker_id="w1", poll_interval=0.01, flush_timeout=1)


def job(job_id: str = "j1", **payload: Any) -> dict[str, Any]:
    return {"id": job_id, "type": "replay", "payload": {"run_id": "run-1", **payload}}


def test_no_job_means_nothing_to_do() -> None:
    server = FakeServer([])
    assert runner_for(server).run_once() is False
    assert server.auth == {"Bearer abb_key"}


def test_replay_job_is_run_and_completed(exporter: abb.InMemoryExporter) -> None:
    server = FakeServer([job(mode="tools")])
    assert runner_for(server).run_once() is True
    result = server.completed["j1"]
    assert result["hits"] == 1
    assert result["misses"] == 0
    assert result["stopped"] is None
    assert result["error"] is None
    root = next(s for s in exporter.spans if s["parent_span_id"] is None)
    assert result["replay_trace_id"] == root["trace_id"]
    assert root["attributes"]["abb.replay_of"] == "run-1"


def test_agent_errors_and_strict_misses_still_complete(exporter: abb.InMemoryExporter) -> None:
    @abb.trace(name="broken")
    def broken(x: int) -> int:
        raise RuntimeError("agent bug")

    @abb.trace(name="other-tool")
    def other(x: int) -> int:
        return double(x + 1)  # different arguments: a strict miss

    server = FakeServer([job("a"), job("b")])
    runner_for(server, broken).run_once()
    runner_for(server, other).run_once()
    assert server.completed["a"]["error"] == "RuntimeError: agent bug"
    assert "cassette miss" in server.completed["b"]["stopped"]


def test_entrypoint_without_a_run_fails_without_retry(exporter: abb.InMemoryExporter) -> None:
    server = FakeServer([job()])
    runner_for(server, untraced).run_once()
    assert server.failed["j1"]["retry"] is False
    assert "did not start a run" in server.failed["j1"]["error"]


def test_bad_payloads_fail_without_retry() -> None:
    server = FakeServer([{"id": "x", "type": "replay", "payload": {}}, job("y", mode="weird")])
    runner = runner_for(server)
    runner.run_once()
    runner.run_once()
    assert server.failed["x"]["retry"] is False
    assert "mode" in server.failed["y"]["error"]


def test_server_errors_are_retried() -> None:
    server = FakeServer([job()], cassette_status=500)
    runner_for(server).run_once()
    assert server.failed["j1"]["retry"] is True


def test_run_forever_stops_after_max_jobs(exporter: abb.InMemoryExporter) -> None:
    server = FakeServer([job("1"), job("2")])
    assert runner_for(server).run_forever(max_jobs=2) == 2
    assert set(server.completed) == {"1", "2"}


def test_run_forever_survives_an_unreachable_server() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    api = RunnerAPI(
        "http://abb.test", "k", client=httpx.Client(transport=httpx.MockTransport(down))
    )
    stop = threading.Event()
    runner = Runner(doubler, api, poll_interval=0.01)
    timer = threading.Timer(0.1, stop.set)
    timer.start()
    assert runner.run_forever(stop=stop) == 0
    api.close()


def test_load_entrypoint(tmp_path: Path) -> None:
    assert load_entrypoint("json:dumps") is json.dumps
    script = tmp_path / "my_agent.py"
    script.write_text("class A:\n    @staticmethod\n    def run(x):\n        return x * 2\n")
    assert load_entrypoint(f"{script}:A.run")(4) == 8
    with pytest.raises(ValueError, match="module:function"):
        load_entrypoint("no_colon")
    with pytest.raises(ValueError, match="not callable"):
        load_entrypoint("json:__name__")


def test_cli(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    assert cli.main([]) == 0
    assert "runner" in capsys.readouterr().out
    monkeypatch.delenv("ABB_API_KEY", raising=False)
    assert cli.main(["runner", "--entrypoint", "json:dumps"]) == 2


def test_cli_runner_once(monkeypatch: pytest.MonkeyPatch) -> None:
    server = FakeServer([])
    real_client = httpx.Client

    def fake_client(*args: Any, **kwargs: Any) -> httpx.Client:
        return real_client(transport=httpx.MockTransport(server.handle))

    monkeypatch.setattr("agentblackbox.runner.httpx.Client", fake_client)
    with capture_spans():
        code = cli.main(
            [
                "runner",
                "--entrypoint",
                "json:dumps",
                "--api-key",
                "k",
                "--api-url",
                "http://x",
                "--once",
            ]
        )
    assert code == 0
    assert server.auth == {"Bearer k"}

from __future__ import annotations

import json
import threading
from typing import Any

import httpx
import pytest

import agentblackbox as abb
from agentblackbox.exporter import HttpExporter


def make_span(i: int) -> dict[str, Any]:
    return {"trace_id": "t" * 32, "span_id": f"{i:016x}", "name": f"s{i}"}


class Recorder:
    """httpx MockTransport handler that records requests and replays scripted statuses."""

    def __init__(self, statuses: list[int] | None = None, fail_network: int = 0) -> None:
        self.requests: list[httpx.Request] = []
        self.statuses = list(statuses or [])
        self.fail_network = fail_network
        self.lock = threading.Lock()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        with self.lock:
            self.requests.append(request)
            if self.fail_network:
                self.fail_network -= 1
                raise httpx.ConnectError("down", request=request)
            status = self.statuses.pop(0) if self.statuses else 202
        return httpx.Response(status, json={})

    def span_ids(self) -> list[str]:
        ids: list[str] = []
        for req in self.requests:
            ids += [s["span_id"] for s in json.loads(req.content)["spans"]]
        return ids


def exporter_for(recorder: Recorder, **kwargs: Any) -> HttpExporter:
    defaults: dict[str, Any] = {"flush_interval": 0.05, "backoff_base": 0.001, "backoff_max": 0.01}
    defaults.update(kwargs)
    return HttpExporter(
        "http://abb.test/", "abb_key", transport=httpx.MockTransport(recorder), **defaults
    )


def test_batches_and_sends_with_auth_and_resource() -> None:
    rec = Recorder()
    exp = exporter_for(rec, batch_size=10)
    exp.export([make_span(i) for i in range(25)])
    assert exp.flush(5)
    exp.shutdown()

    assert sorted(rec.span_ids()) == sorted(make_span(i)["span_id"] for i in range(25))
    assert all(len(json.loads(r.content)["spans"]) <= 10 for r in rec.requests)
    req = rec.requests[0]
    assert str(req.url) == "http://abb.test/v1/traces"
    assert req.headers["Authorization"] == "Bearer abb_key"
    assert req.headers["Idempotency-Key"]
    body = json.loads(req.content)
    assert body["resource"]["telemetry.sdk.name"] == "agentblackbox"
    assert exp.sent == 25


def test_retries_on_5xx_429_and_network_errors() -> None:
    rec = Recorder(statuses=[503, 429], fail_network=1)
    exp = exporter_for(rec)
    exp.export([make_span(1)])
    assert exp.flush(5)
    exp.shutdown()
    assert len(rec.requests) == 4
    assert exp.sent == 1
    assert exp.failed == 0


def test_drops_on_4xx_without_retry(caplog: pytest.LogCaptureFixture) -> None:
    rec = Recorder(statuses=[401])
    exp = exporter_for(rec)
    exp.export([make_span(1)])
    assert exp.flush(5)
    exp.shutdown()
    assert len(rec.requests) == 1
    assert exp.failed == 1
    assert "rejected" in caplog.text


def test_gives_up_after_max_retries() -> None:
    rec = Recorder(statuses=[500] * 10)
    exp = exporter_for(rec, max_retries=2)
    exp.export([make_span(1)])
    assert exp.flush(5)
    exp.shutdown()
    assert len(rec.requests) == 3
    assert exp.failed == 1


def test_queue_overflow_drops_instead_of_blocking() -> None:
    gate = threading.Event()

    def slow(request: httpx.Request) -> httpx.Response:
        gate.wait(5)
        return httpx.Response(202)

    exp = HttpExporter(
        "http://abb.test", "k", max_queue_size=2, batch_size=1, transport=httpx.MockTransport(slow)
    )
    exp.export([make_span(i) for i in range(10)])
    assert exp.dropped >= 7
    gate.set()
    exp.shutdown()


def test_export_after_shutdown_is_ignored() -> None:
    rec = Recorder()
    exp = exporter_for(rec)
    exp.shutdown()
    exp.export([make_span(1)])
    assert rec.requests == []


def test_configure_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    from agentblackbox import config as cfg

    previous = cfg._config
    try:
        monkeypatch.setenv("ABB_API_KEY", "abb_env")
        monkeypatch.setenv("ABB_API_URL", "http://env.test")
        conf = abb.configure()
        assert isinstance(conf.exporter, HttpExporter)
        monkeypatch.delenv("ABB_API_KEY")
        assert isinstance(abb.configure().exporter, abb.NoopExporter)
        monkeypatch.setenv("ABB_ENABLED", "false")
        assert abb.configure(api_key="x").enabled is False
        assert abb.flush(1)
    finally:
        cfg._config = previous


def test_in_memory_batch_payload() -> None:
    mem = abb.InMemoryExporter()
    mem.export([make_span(1)])
    assert mem.batch()["spans"] == [make_span(1)]
    mem.clear()
    assert mem.spans == []

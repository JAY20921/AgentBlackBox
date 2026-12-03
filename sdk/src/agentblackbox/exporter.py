"""Span exporters: batching HTTP exporter, in-memory exporter (tests), and a no-op."""

from __future__ import annotations

import hashlib
import logging
import queue
import random
import threading
import time
from typing import Any, Protocol

import httpx

from agentblackbox import __version__

logger = logging.getLogger("agentblackbox")

WireSpan = dict[str, Any]


class SpanExporter(Protocol):
    def export(self, spans: list[WireSpan]) -> None: ...
    def flush(self, timeout: float = 5.0) -> bool: ...
    def shutdown(self, timeout: float = 5.0) -> None: ...


class NoopExporter:
    """Drops everything. Used when no API key or exporter is configured."""

    def export(self, spans: list[WireSpan]) -> None:
        return None

    def flush(self, timeout: float = 5.0) -> bool:
        return True

    def shutdown(self, timeout: float = 5.0) -> None:
        return None


class InMemoryExporter:
    """Keeps exported spans in a list. Handy in tests and notebooks."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._spans: list[WireSpan] = []

    def export(self, spans: list[WireSpan]) -> None:
        with self._lock:
            self._spans.extend(spans)

    @property
    def spans(self) -> list[WireSpan]:
        with self._lock:
            return list(self._spans)

    def clear(self) -> None:
        with self._lock:
            self._spans.clear()

    def batch(self, resource: dict[str, Any] | None = None) -> dict[str, Any]:
        """The spans as a `POST /v1/traces` payload."""
        return {"resource": resource or default_resource(), "spans": self.spans}

    def flush(self, timeout: float = 5.0) -> bool:
        return True

    def shutdown(self, timeout: float = 5.0) -> None:
        return None


def default_resource(service_name: str = "agent") -> dict[str, Any]:
    return {
        "service.name": service_name,
        "telemetry.sdk.name": "agentblackbox",
        "telemetry.sdk.language": "python",
        "telemetry.sdk.version": __version__,
    }


class HttpExporter:
    """Batches spans on a background thread and POSTs them to ``{api_url}/v1/traces``.

    Never blocks the agent: if the queue is full, spans are dropped with a warning. Failed sends
    are retried with exponential backoff and jitter on network errors, 429 and 5xx responses.
    Other 4xx responses are logged and dropped. Ingest is idempotent per span id, so retries are
    safe.
    """

    def __init__(
        self,
        api_url: str,
        api_key: str,
        *,
        service_name: str = "agent",
        batch_size: int = 100,
        flush_interval: float = 1.0,
        max_queue_size: int = 10_000,
        max_retries: int = 5,
        backoff_base: float = 0.5,
        backoff_max: float = 8.0,
        timeout: float = 10.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._url = api_url.rstrip("/") + "/v1/traces"
        self._resource = default_resource(service_name)
        self._batch_size = batch_size
        self._flush_interval = flush_interval
        self._max_retries = max_retries
        self._backoff_base = backoff_base
        self._backoff_max = backoff_max
        self._queue: queue.Queue[WireSpan] = queue.Queue(maxsize=max_queue_size)
        self._client = httpx.Client(
            timeout=timeout,
            transport=transport,
            headers={
                "Authorization": f"Bearer {api_key}",
                "User-Agent": f"agentblackbox/{__version__}",
            },
        )
        self._stop = threading.Event()
        self._flush_now = threading.Event()
        self._thread: threading.Thread | None = None
        self._thread_lock = threading.Lock()
        self.dropped = 0
        self.sent = 0
        self.failed = 0

    # -------------------------------------------------------------- public API
    def export(self, spans: list[WireSpan]) -> None:
        if self._stop.is_set():
            return
        self._ensure_thread()
        for span in spans:
            try:
                self._queue.put_nowait(span)
            except queue.Full:
                self.dropped += 1
                if self.dropped == 1 or self.dropped % 1000 == 0:
                    logger.warning(
                        "agentblackbox: export queue full, dropped %d spans", self.dropped
                    )

    def flush(self, timeout: float = 5.0) -> bool:
        """Block until every queued span has been sent (or given up on). True if drained."""
        deadline = time.monotonic() + timeout
        self._flush_now.set()
        with self._queue.all_tasks_done:
            while self._queue.unfinished_tasks:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._queue.all_tasks_done.wait(remaining)
        return True

    def shutdown(self, timeout: float = 5.0) -> None:
        self.flush(timeout)
        self._stop.set()
        self._flush_now.set()
        if self._thread is not None:
            self._thread.join(timeout)
        self._client.close()

    # -------------------------------------------------------------- worker
    def _ensure_thread(self) -> None:
        if self._thread is not None:
            return
        with self._thread_lock:
            if self._thread is None:
                self._thread = threading.Thread(
                    target=self._run, name="agentblackbox-exporter", daemon=True
                )
                self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                first = self._queue.get(timeout=0.1)
            except queue.Empty:
                continue
            batch = [first]
            linger_until = time.monotonic() + self._flush_interval
            while len(batch) < self._batch_size:
                if self._flush_now.is_set():
                    try:
                        batch.append(self._queue.get_nowait())
                        continue
                    except queue.Empty:
                        break
                remaining = linger_until - time.monotonic()
                if remaining <= 0:
                    break
                try:
                    batch.append(self._queue.get(timeout=min(remaining, 0.05)))
                except queue.Empty:
                    continue
            try:
                self._send(batch)
            finally:
                for _ in batch:
                    self._queue.task_done()
                if self._queue.unfinished_tasks == 0:
                    self._flush_now.clear()

    def _send(self, batch: list[WireSpan]) -> None:
        payload = {"resource": self._resource, "spans": batch}
        key = hashlib.sha256("".join(s["span_id"] for s in batch).encode()).hexdigest()
        for attempt in range(self._max_retries + 1):
            try:
                resp = self._client.post(self._url, json=payload, headers={"Idempotency-Key": key})
            except httpx.TransportError as exc:
                reason = f"network error: {exc}"
            else:
                if resp.status_code < 300:
                    self.sent += len(batch)
                    return
                if resp.status_code != 429 and resp.status_code < 500:
                    self.failed += len(batch)
                    logger.error(
                        "agentblackbox: ingest rejected %d spans (HTTP %d): %s",
                        len(batch),
                        resp.status_code,
                        resp.text[:500],
                    )
                    return
                reason = f"HTTP {resp.status_code}"
            if attempt < self._max_retries and not self._stop.is_set():
                delay = min(self._backoff_max, self._backoff_base * 2**attempt)
                time.sleep(delay * (0.5 + random.random() / 2))
            else:
                logger.warning("agentblackbox: giving up on %d spans (%s)", len(batch), reason)
        self.failed += len(batch)

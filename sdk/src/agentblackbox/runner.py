"""`abb runner`: executes replay jobs next to your agent code.

The server never runs agent code. Replays requested from the UI or API are queued as jobs;
a runner started with your agent's entrypoint claims them, replays the run with its cassette,
sends the new run's spans, and reports back so the server can compute the divergence::

    abb runner --entrypoint my_pkg.agent:answer        # or path/to/file.py:answer

The entrypoint is called with the original run's input (see `replay.call_entrypoint`) and
must start a run itself (``@abb.trace`` or ``abb.run``).
"""

from __future__ import annotations

import importlib
import importlib.util
import logging
import os
import socket
import sys
import threading
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import httpx

from agentblackbox.cassette import Cassette
from agentblackbox.config import flush
from agentblackbox.replay import MissPolicy, ReplayMode, ReplayStop, call_entrypoint, replay

logger = logging.getLogger("agentblackbox.runner")

JOB_TYPES = ("replay",)


class RunnerError(Exception):
    """A job that cannot succeed by retrying (bad payload, entrypoint did not start a run)."""


def load_entrypoint(spec: str) -> Callable[..., Any]:
    """Resolve ``package.module:function`` or ``path/to/file.py:function``."""
    module_ref, sep, attr = spec.rpartition(":")
    if not sep or not module_ref or not attr:
        raise ValueError(f"entrypoint must look like 'module:function', got {spec!r}")
    if module_ref.endswith(".py") or "/" in module_ref or "\\" in module_ref:
        path = Path(module_ref).resolve()
        module_spec = importlib.util.spec_from_file_location(path.stem, path)
        if module_spec is None or module_spec.loader is None:
            raise ValueError(f"cannot load {path}")
        module = importlib.util.module_from_spec(module_spec)
        sys.modules[module_spec.name] = module
        module_spec.loader.exec_module(module)
    else:
        if os.getcwd() not in sys.path:
            sys.path.insert(0, os.getcwd())
        module = importlib.import_module(module_ref)
    target: Any = module
    for part in attr.split("."):
        target = getattr(target, part)
    if not callable(target):
        raise ValueError(f"{spec!r} is not callable")
    return cast(Callable[..., Any], target)


class RunnerAPI:
    """The few server endpoints a runner uses. Authenticated with a project API key."""

    def __init__(
        self,
        api_url: str,
        api_key: str,
        *,
        client: httpx.Client | None = None,
        timeout: float = 30.0,
    ) -> None:
        self._client = client or httpx.Client(timeout=timeout)
        self._base = api_url.rstrip("/")
        self._headers = {"Authorization": f"Bearer {api_key}"}

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        response = self._client.request(
            method, f"{self._base}{path}", headers=self._headers, **kwargs
        )
        response.raise_for_status()
        return response

    def claim(self, worker_id: str, lease_seconds: int) -> dict[str, Any] | None:
        response = self._request(
            "POST",
            "/v1/jobs/claim",
            json={"types": list(JOB_TYPES), "worker_id": worker_id, "lease_seconds": lease_seconds},
        )
        if response.status_code == httpx.codes.NO_CONTENT:
            return None
        return cast(dict[str, Any], response.json())

    def cassette(self, run_id: str) -> Cassette:
        return Cassette.from_dict(self._request("GET", f"/v1/runs/{run_id}/cassette").json())

    def complete(self, job_id: str, result: dict[str, Any]) -> None:
        self._request("POST", f"/v1/jobs/{job_id}/complete", json={"result": result})

    def fail(self, job_id: str, error: str, *, retry: bool) -> None:
        self._request("POST", f"/v1/jobs/{job_id}/fail", json={"error": error, "retry": retry})

    def close(self) -> None:
        self._client.close()


class Runner:
    def __init__(
        self,
        entrypoint: Callable[..., Any],
        api: RunnerAPI,
        *,
        worker_id: str | None = None,
        poll_interval: float = 2.0,
        lease_seconds: int = 600,
        flush_timeout: float = 30.0,
    ) -> None:
        self.entrypoint = entrypoint
        self.api = api
        self.worker_id = worker_id or f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
        self.poll_interval = poll_interval
        self.lease_seconds = lease_seconds
        self.flush_timeout = flush_timeout

    def run_job(self, job: dict[str, Any]) -> dict[str, Any]:
        """Replay one job's run. Returns the job result; raises `RunnerError` on bad jobs."""
        payload = job.get("payload") or {}
        run_id = payload.get("run_id")
        if not run_id:
            raise RunnerError("job payload has no run_id")
        mode = cast(ReplayMode, payload.get("mode") or "tools")
        on_miss = cast(MissPolicy, payload.get("on_miss") or "strict")
        cassette = self.api.cassette(str(run_id))

        stopped: str | None = None
        error: str | None = None
        try:
            with replay(cassette, mode=mode, on_miss=on_miss) as session:
                try:
                    call_entrypoint(self.entrypoint, cassette.input)
                except ReplayStop as exc:
                    stopped = str(exc)
                except Exception as exc:  # the agent failed: still a valid replay outcome
                    error = f"{type(exc).__qualname__}: {exc}"
        except ValueError as exc:
            raise RunnerError(str(exc)) from exc
        flushed = flush(self.flush_timeout)
        if session.trace_id is None:
            raise RunnerError(
                "the entrypoint did not start a run; decorate it with @abb.trace or use abb.run()"
            )
        return {
            "replay_trace_id": session.trace_id,
            "stopped": stopped,
            "error": error,
            "flushed": flushed,
            **session.stats.as_dict(),
        }

    def run_once(self) -> bool:
        """Claim and run at most one job. Returns whether a job was claimed."""
        job = self.api.claim(self.worker_id, self.lease_seconds)
        if job is None:
            return False
        job_id = str(job["id"])
        logger.info("running %s job %s", job.get("type"), job_id)
        try:
            result = self.run_job(job)
        except RunnerError as exc:
            logger.warning("job %s failed: %s", job_id, exc)
            self.api.fail(job_id, str(exc), retry=False)
        except Exception as exc:
            logger.exception("job %s failed", job_id)
            self.api.fail(job_id, f"{type(exc).__qualname__}: {exc}", retry=True)
        else:
            self.api.complete(job_id, result)
            logger.info("job %s done (replay trace %s)", job_id, result["replay_trace_id"])
        return True

    def run_forever(
        self, *, max_jobs: int | None = None, stop: threading.Event | None = None
    ) -> int:
        """Poll for jobs until ``stop`` is set or ``max_jobs`` have run. Returns the job count."""
        done = 0
        stop = stop or threading.Event()
        while not stop.is_set() and (max_jobs is None or done < max_jobs):
            try:
                claimed = self.run_once()
            except httpx.HTTPError as exc:
                logger.warning("server unreachable: %s", exc)
                claimed = False
            if claimed:
                done += 1
            else:
                stop.wait(self.poll_interval)
        return done

"""Deterministic replay: re-run an agent with recorded LLM and tool calls served from a cassette.

    cassette = abb.Cassette.load("run.json")
    with abb.replay(cassette, mode="full") as session:
        my_agent(**cassette.input)

Modes:
    ``tools`` (default)  tools are served from the cassette, the LLM is called live. Answers
                         "given an identical environment, does the model behave the same?"
    ``full``             LLM calls are served too. Fully deterministic; for testing agent code.

Cache-miss policies (a call that is not in the cassette):
    ``strict`` (default) stop the replay: raises `CassetteMiss`, which derives from
                         ``BaseException`` so an agent's ``except Exception`` cannot swallow it.
    ``error``            raise `CassetteMissError` (an ``Exception``) from the call, like a tool
                         failure, so the agent can handle it and continue.
    ``live``             make the real call and mark the step ``abb.replay.source = "live"``.

Only calls that go through ``@abb.tool`` and wrapped LLM clients are served. Time, randomness
and direct HTTP calls are not, unless you route them through tools (see `abb.now`, `abb.random`).
Context variables do not cross into threads you start yourself.
"""

from __future__ import annotations

import asyncio
import builtins
import contextvars
import inspect
import sys
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Literal, NoReturn, get_args

from agentblackbox import semconv as sc
from agentblackbox.cassette import Cassette, CassetteEntry, OccurrenceCounter

ReplayMode = Literal["tools", "full"]
MissPolicy = Literal["strict", "live", "error"]
REPLAY_MODES: tuple[str, ...] = get_args(ReplayMode)
MISS_POLICIES: tuple[str, ...] = get_args(MissPolicy)
REPLAY_TAG = "replay"


class ReplayStop(BaseException):
    """Stops a replay. Derives from BaseException so ``except Exception`` does not catch it."""


class CassetteMiss(ReplayStop):
    """A call was not in the cassette under the ``strict`` policy."""

    def __init__(self, kind: str, name: str, occurrence: int) -> None:
        super().__init__(f"cassette miss: {kind} {name!r} (occurrence {occurrence})")
        self.kind = kind
        self.name = name
        self.occurrence = occurrence


class CassetteMissError(Exception):
    """A call was not in the cassette under the ``error`` policy."""

    def __init__(self, kind: str, name: str, occurrence: int) -> None:
        super().__init__(f"cassette miss: {kind} {name!r} (occurrence {occurrence})")
        self.kind = kind
        self.name = name
        self.occurrence = occurrence


class RecordedError(Exception):
    """Re-raised for a recorded failure whose exception type cannot be rebuilt."""

    def __init__(self, type_name: str, message: str) -> None:
        super().__init__(f"{type_name}: {message}" if message else type_name)
        self.type_name = type_name
        self.message = message


@dataclass
class ReplayStats:
    hits: int = 0
    misses: int = 0
    live: int = 0
    miss_details: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "hits": self.hits,
            "misses": self.misses,
            "live": self.live,
            "miss_details": self.miss_details[:20],
        }


class ReplaySession:
    """State of one replay: the indexed cassette, occurrence counters and statistics."""

    def __init__(
        self, cassette: Cassette, *, mode: ReplayMode = "tools", on_miss: MissPolicy = "strict"
    ) -> None:
        if mode not in REPLAY_MODES:
            raise ValueError(f"mode must be one of {REPLAY_MODES}, got {mode!r}")
        if on_miss not in MISS_POLICIES:
            raise ValueError(f"on_miss must be one of {MISS_POLICIES}, got {on_miss!r}")
        self.cassette = cassette
        self.mode: ReplayMode = mode
        self.on_miss: MissPolicy = on_miss
        self.stats = ReplayStats()
        self.trace_id: str | None = None
        self._index = cassette.index()
        self._counter = OccurrenceCounter()
        self._lock = threading.Lock()

    def serves(self, kind: str) -> bool:
        """Whether calls of this kind come from the cassette in this mode."""
        if kind == sc.Kind.CHAT:
            return self.mode == "full"
        return kind in (sc.Kind.EXECUTE_TOOL, sc.Kind.MCP_CALL)

    def lookup(self, kind: str, name: str, digest: str) -> tuple[CassetteEntry | None, int]:
        """The recorded entry for this call (or ``None``) and the call's occurrence index."""
        occurrence = self._counter.next(kind, name, digest)
        entries = self._index.get((kind, name, digest), [])
        entry = entries[occurrence] if occurrence < len(entries) else None
        with self._lock:
            if entry is None:
                self.stats.misses += 1
                self.stats.miss_details.append(
                    {"kind": kind, "name": name, "digest": digest, "occurrence": occurrence}
                )
            else:
                self.stats.hits += 1
        return entry, occurrence

    def handle_miss(self, kind: str, name: str, occurrence: int) -> None:
        """Apply the miss policy: raise, or return to let the call run live."""
        if self.on_miss == "strict":
            raise CassetteMiss(kind, name, occurrence)
        if self.on_miss == "error":
            raise CassetteMissError(kind, name, occurrence)
        with self._lock:
            self.stats.live += 1

    def claim_root(self, trace_id: str | None) -> bool:
        """The first run started during the replay is the replay run. True for that one."""
        with self._lock:
            if self.trace_id is not None or trace_id is None:
                return False
            self.trace_id = trace_id
            return True

    def root_attributes(self) -> dict[str, Any]:
        attrs: dict[str, Any] = {sc.ABB_REPLAY_MODE: self.mode}
        if self.cassette.run_id:
            attrs[sc.ABB_REPLAY_OF] = self.cassette.run_id
        return attrs


_current_replay: contextvars.ContextVar[ReplaySession | None] = contextvars.ContextVar(
    "agentblackbox_current_replay", default=None
)


def current_replay() -> ReplaySession | None:
    return _current_replay.get()


@contextmanager
def replay(
    cassette: Cassette, *, mode: ReplayMode = "tools", on_miss: MissPolicy = "strict"
) -> Iterator[ReplaySession]:
    """Serve recorded calls from ``cassette`` inside the block. See the module docstring."""
    session = ReplaySession(cassette, mode=mode, on_miss=on_miss)
    token = _current_replay.set(session)
    try:
        yield session
    finally:
        _current_replay.reset(token)


# ------------------------------------------------------------------ helpers
def _resolve_exception_type(module: str | None, qualname: str) -> type[Exception] | None:
    """An already-imported exception class by module and qualname. Never imports anything."""
    owner: Any = builtins if module in (None, "builtins") else sys.modules.get(module)
    if owner is None:
        return None
    obj: Any = owner
    for part in qualname.split("."):
        obj = getattr(obj, part, None)
        if obj is None:
            return None
    if isinstance(obj, type) and issubclass(obj, Exception):
        return obj
    return None


def raise_recorded(error: dict[str, Any]) -> NoReturn:
    """Raise a recorded failure again, as its original type when that is possible."""
    type_name = str(error.get("type") or "Error")
    message = str(error.get("message") or "")
    exc_type = _resolve_exception_type(error.get("module"), type_name)
    if exc_type is not None:
        try:
            exc = exc_type(message)
        except Exception:
            exc = None
        if exc is not None:
            raise exc
    raise RecordedError(type_name, message)


def call_entrypoint(entry: Callable[..., Any], value: Any) -> Any:
    """Call an agent entrypoint with a recorded run input.

    A dict input whose keys bind to the signature is passed as keyword arguments (this matches
    what ``@abb.trace`` records); anything else is passed as the single positional argument.
    Coroutine results are run to completion.
    """
    if isinstance(value, dict):
        try:
            inspect.signature(entry).bind(**value)
        except (TypeError, ValueError):
            result = entry(value)
        else:
            result = entry(**value)
    elif value is None:
        try:
            inspect.signature(entry).bind()
        except (TypeError, ValueError):
            result = entry(value)
        else:
            result = entry()
    else:
        result = entry(value)
    if inspect.isawaitable(result):
        return asyncio.run(_await(result))
    return result


async def _await(awaitable: Any) -> Any:
    return await awaitable

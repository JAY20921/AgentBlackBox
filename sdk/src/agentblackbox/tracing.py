"""Runs and steps: spans, context propagation, context managers and decorators.

A *run* is one agent execution (one OTel trace). Its root span has kind ``invoke_agent``.
A *step* is any child span (LLM call, tool call, sub-agent, custom). Spans are exported once,
when they end.
"""

from __future__ import annotations

import contextvars
import datetime as dt
import functools
import inspect
import random
import secrets
import threading
import traceback
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from typing import Any, Literal, TypeVar, cast, overload

from agentblackbox import semconv as sc
from agentblackbox.cassette import OccurrenceCounter, args_digest, format_key
from agentblackbox.config import get_config
from agentblackbox.replay import REPLAY_TAG, ReplaySession, current_replay, raise_recorded
from agentblackbox.serialize import to_jsonable, truncate

F = TypeVar("F", bound=Callable[..., Any])
Status = Literal["unset", "ok", "error"]


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def new_trace_id() -> str:
    return uuid.uuid4().hex


def new_span_id() -> str:
    return secrets.token_hex(8)


class RunState:
    """State shared by every span of one run."""

    def __init__(self, trace_id: str | None = None) -> None:
        self.trace_id = trace_id or new_trace_id()
        self.occurrences = OccurrenceCounter()
        self._seq = 0
        self._lock = threading.Lock()

    def next_seq(self) -> int:
        with self._lock:
            seq = self._seq
            self._seq += 1
            return seq


class Span:
    """A recorded step. Not recording (``recording=False``) means every method is a no-op."""

    def __init__(
        self,
        *,
        run: RunState | None,
        name: str,
        kind: str = sc.Kind.CUSTOM,
        parent_span_id: str | None = None,
        attributes: Mapping[str, Any] | None = None,
        start_time: dt.datetime | None = None,
    ) -> None:
        self.run = run
        self.recording = run is not None
        self.name = name
        self.kind = kind
        self.span_id = new_span_id()
        self.parent_span_id = parent_span_id
        self.start_time = start_time or _now()
        self.end_time: dt.datetime | None = None
        self.status: Status = "unset"
        self.error: dict[str, Any] | None = None
        self.attributes: dict[str, Any] = {}
        self._ended = False
        if run is not None:
            self.attributes[sc.ABB_SEQ] = run.next_seq()
            if kind in (sc.Kind.INVOKE_AGENT, sc.Kind.CHAT, sc.Kind.EXECUTE_TOOL):
                self.attributes[sc.GEN_AI_OPERATION_NAME] = kind
        if attributes:
            self.set_attributes(attributes)

    @property
    def trace_id(self) -> str | None:
        return self.run.trace_id if self.run else None

    @property
    def seq(self) -> int | None:
        value = self.attributes.get(sc.ABB_SEQ)
        return value if isinstance(value, int) else None

    # -------------------------------------------------------------- attributes
    def set_attribute(
        self, key: str, value: Any, *, max_chars: int | Literal["default"] | None = "default"
    ) -> None:
        if not self.recording or value is None:
            return
        limit = get_config().max_field_chars if max_chars == "default" else max_chars
        self.attributes[key] = to_jsonable(value, limit)

    def set_attributes(self, attributes: Mapping[str, Any]) -> None:
        for key, value in attributes.items():
            self.set_attribute(key, value)

    def set_input(self, value: Any) -> None:
        self.set_attribute(sc.ABB_INPUT, value)

    def set_output(self, value: Any) -> None:
        self.set_attribute(sc.ABB_OUTPUT, value)

    def set_status(self, status: Status) -> None:
        if self.recording:
            self.status = status

    def record_exception(self, exc: BaseException) -> None:
        if not self.recording:
            return
        limit = get_config().max_field_chars
        self.status = "error"
        self.error = {
            "type": type(exc).__qualname__,
            "module": type(exc).__module__,
            "message": truncate(str(exc), limit),
            "stacktrace": truncate(
                "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)), limit
            ),
        }
        self.attributes[sc.ERROR_TYPE] = type(exc).__qualname__

    # -------------------------------------------------------------- lifecycle
    def end(self, end_time: dt.datetime | None = None) -> None:
        """Finish the span and hand it to the exporter. Idempotent."""
        if self._ended:
            return
        self._ended = True
        self.end_time = end_time or _now()
        if not self.recording:
            return
        if self.status == "unset":
            self.status = "ok"
        config = get_config()
        if config.enabled:
            config.exporter.export([self.to_wire()])

    def to_wire(self) -> dict[str, Any]:
        return {
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "parent_span_id": self.parent_span_id,
            "name": self.name,
            "kind": self.kind,
            "start_time": self.start_time.isoformat(),
            "end_time": self.end_time.isoformat() if self.end_time else None,
            "status": self.status,
            "attributes": dict(self.attributes),
            "error": self.error,
        }


NOOP_SPAN = Span(run=None, name="noop")

_current_span: contextvars.ContextVar[Span | None] = contextvars.ContextVar(
    "agentblackbox_current_span", default=None
)


def current_span() -> Span | None:
    return _current_span.get()


def current_trace_id() -> str | None:
    span = _current_span.get()
    return span.trace_id if span else None


def record_cache_key(span: Span, kind: str, name: str, digest: str) -> None:
    """Set ``abb.cache_key`` on a recording span (occurrences are counted per run)."""
    if span.run is None:
        return
    occurrence = span.run.occurrences.next(kind, name, digest)
    span.set_attribute(sc.ABB_CACHE_KEY, format_key(kind, name, digest, occurrence))


# ------------------------------------------------------------------ explicit start/end API
def start_run(
    name: str = "agent_run",
    *,
    input: Any = None,
    tags: list[str] | None = None,
    metadata: Mapping[str, Any] | None = None,
    agent_name: str | None = None,
    trace_id: str | None = None,
    attributes: Mapping[str, Any] | None = None,
) -> Span:
    """Start a run's root span without making it current (see `run()` for the usual way)."""
    root = Span(run=RunState(trace_id), name=name, kind=sc.Kind.INVOKE_AGENT)
    root.set_attribute(sc.GEN_AI_AGENT_NAME, agent_name or name)
    root.set_input(input)
    if tags:
        root.set_attribute(sc.ABB_RUN_TAGS, list(tags))
    if metadata:
        root.set_attribute(sc.ABB_RUN_METADATA, dict(metadata))
    if attributes:
        root.set_attributes(attributes)
    session = current_replay()
    if session is not None and session.claim_root(root.trace_id):
        root.set_attributes(session.root_attributes())
        root.set_attribute(sc.ABB_RUN_TAGS, [*(tags or []), REPLAY_TAG])
    return root


def start_span(
    name: str,
    kind: str = sc.Kind.CUSTOM,
    *,
    parent: Span | None = None,
    attributes: Mapping[str, Any] | None = None,
) -> Span:
    """Start a child of ``parent`` (default: the current span). Outside a run it is a no-op span."""
    parent = parent or _current_span.get()
    if parent is None or not parent.recording:
        return NOOP_SPAN
    return Span(
        run=parent.run,
        name=name,
        kind=kind,
        parent_span_id=parent.span_id,
        attributes=attributes,
    )


@contextmanager
def use_span(span: Span, *, end_on_exit: bool = True) -> Iterator[Span]:
    """Make ``span`` current for the block. Records exceptions and ends it on exit."""
    token = _current_span.set(span)
    try:
        yield span
    except BaseException as exc:
        if not isinstance(exc, GeneratorExit):
            span.record_exception(exc)
        raise
    finally:
        _current_span.reset(token)
        if end_on_exit:
            span.end()


# ------------------------------------------------------------------ context managers
class RunHandle:
    """What `with abb.run(...) as r` gives you."""

    def __init__(self, span: Span) -> None:
        self.span = span

    @property
    def trace_id(self) -> str | None:
        return self.span.trace_id

    def set_output(self, value: Any) -> None:
        self.span.set_output(value)

    def set_outcome(self, outcome: Literal["pass", "fail"], reason: str | None = None) -> None:
        """Label the run (an *assertion* label). Use for task-specific success checks."""
        if outcome not in ("pass", "fail"):
            raise ValueError("outcome must be 'pass' or 'fail'")
        self.span.set_attribute(sc.ABB_RUN_OUTCOME, outcome)
        self.span.set_attribute(sc.ABB_RUN_OUTCOME_REASON, reason)

    def set_metadata(self, key: str, value: Any) -> None:
        meta = dict(self.span.attributes.get(sc.ABB_RUN_METADATA) or {})
        meta[key] = value
        self.span.set_attribute(sc.ABB_RUN_METADATA, meta)

    def add_tags(self, *tags: str) -> None:
        existing = list(self.span.attributes.get(sc.ABB_RUN_TAGS) or [])
        self.span.set_attribute(sc.ABB_RUN_TAGS, existing + [t for t in tags if t not in existing])


@contextmanager
def run(
    name: str = "agent_run",
    *,
    input: Any = None,
    tags: list[str] | None = None,
    metadata: Mapping[str, Any] | None = None,
    agent_name: str | None = None,
) -> Iterator[RunHandle]:
    """Record a run. Nested inside another run, it becomes an ``invoke_agent`` child step."""
    parent = _current_span.get()
    if parent is not None and parent.recording:
        span = start_span(name, sc.Kind.INVOKE_AGENT, parent=parent)
        span.set_attribute(sc.GEN_AI_AGENT_NAME, agent_name or name)
        span.set_input(input)
    else:
        span = start_run(name, input=input, tags=tags, metadata=metadata, agent_name=agent_name)
    with use_span(span):
        yield RunHandle(span)


@contextmanager
def step(
    name: str,
    kind: str = sc.Kind.CUSTOM,
    *,
    input: Any = None,
    attributes: Mapping[str, Any] | None = None,
) -> Iterator[Span]:
    """Record a step inside the current run (no-op outside a run)."""
    span = start_span(name, kind, attributes=attributes)
    span.set_input(input)
    with use_span(span):
        yield span


# ------------------------------------------------------------------ decorators
def _bound_arguments(
    func: Callable[..., Any], args: tuple[Any, ...], kwargs: dict[str, Any]
) -> dict[str, Any]:
    try:
        bound = inspect.signature(func).bind_partial(*args, **kwargs)
    except (TypeError, ValueError):
        return {"args": list(args), "kwargs": kwargs}
    arguments = dict(bound.arguments)
    for skip in ("self", "cls"):
        arguments.pop(skip, None)
    return arguments


def _wrap(
    func: F, enter: Callable[[dict[str, Any]], Any], on_result: Callable[[Any, Any], None]
) -> F:
    """Wrap sync or async ``func`` in a context manager produced by ``enter(arguments)``."""
    if inspect.iscoroutinefunction(func):

        @functools.wraps(func)
        async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
            with enter(_bound_arguments(func, args, kwargs)) as handle:
                result = await func(*args, **kwargs)
                on_result(handle, result)
                return result

        return cast(F, async_wrapper)

    @functools.wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        with enter(_bound_arguments(func, args, kwargs)) as handle:
            result = func(*args, **kwargs)
            on_result(handle, result)
            return result

    return cast(F, wrapper)


@overload
def trace(func: F, /) -> F: ...
@overload
def trace(*, name: str | None = None, kind: str = sc.Kind.CUSTOM) -> Callable[[F], F]: ...
def trace(
    func: F | None = None, /, *, name: str | None = None, kind: str = sc.Kind.CUSTOM
) -> F | Callable[[F], F]:
    """Trace a function. Called outside a run, it *starts* a run; inside one, it is a step.

    The arguments become the input and the return value becomes the output.
    """

    def decorate(f: F) -> F:
        span_name = name or f.__qualname__

        def enter(arguments: dict[str, Any]) -> Any:
            parent = _current_span.get()
            if parent is None or not parent.recording:
                return run(span_name, input=arguments)
            return step(span_name, kind, input=arguments)

        def on_result(handle: RunHandle | Span, result: Any) -> None:
            handle.set_output(result)

        return _wrap(f, enter, on_result)

    return decorate(func) if func is not None else decorate


@overload
def tool(func: F, /) -> F: ...
@overload
def tool(*, name: str | None = None) -> Callable[[F], F]: ...
def tool(func: F | None = None, /, *, name: str | None = None) -> F | Callable[[F], F]:
    """Record calls to a tool function as ``execute_tool`` steps (arguments and result).

    During a replay (`agentblackbox.replay`), recorded results are returned instead of calling
    the function. Arguments and results are stored untruncated, because replay serves them.
    """

    def decorate(f: F) -> F:
        tool_name = name or f.__name__
        kind = sc.Kind.EXECUTE_TOOL

        def begin(
            args: tuple[Any, ...], kwargs: dict[str, Any]
        ) -> tuple[Span, ReplaySession | None, Any]:
            arguments = _bound_arguments(f, args, kwargs)
            span = start_span(f"execute_tool {tool_name}", kind)
            span.set_attribute(sc.GEN_AI_TOOL_NAME, tool_name)
            span.set_attribute(sc.GEN_AI_TOOL_CALL_ARGUMENTS, arguments, max_chars=None)
            session = current_replay()
            if not span.recording and session is None:
                return span, None, None
            digest = args_digest(kind, tool_name, arguments)
            record_cache_key(span, kind, tool_name, digest)
            if session is None or not session.serves(kind):
                return span, None, None
            return span, session, session.lookup(kind, tool_name, digest)

        def serve(span: Span, session: ReplaySession | None, found: Any) -> tuple[bool, Any]:
            """(True, recorded result) when served from the cassette; raises recorded errors."""
            if session is None:
                return False, None
            entry, occurrence = found
            if entry is None:
                session.handle_miss(kind, tool_name, occurrence)
                span.set_attribute(sc.ABB_REPLAY_SOURCE, "live")
                return False, None
            span.set_attribute(sc.ABB_REPLAY_SOURCE, "cassette")
            if entry.error:
                raise_recorded(entry.error)
            return True, entry.response

        if inspect.iscoroutinefunction(f):

            @functools.wraps(f)
            async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
                span, session, found = begin(args, kwargs)
                with use_span(span):
                    served, result = serve(span, session, found)
                    if not served:
                        result = await f(*args, **kwargs)
                    span.set_attribute(sc.GEN_AI_TOOL_CALL_RESULT, result, max_chars=None)
                    return result

            return cast(F, async_wrapper)

        @functools.wraps(f)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            span, session, found = begin(args, kwargs)
            with use_span(span):
                served, result = serve(span, session, found)
                if not served:
                    result = f(*args, **kwargs)
                span.set_attribute(sc.GEN_AI_TOOL_CALL_RESULT, result, max_chars=None)
                return result

        return cast(F, wrapper)

    return decorate(func) if func is not None else decorate


# ------------------------------------------------------------------ replayable non-determinism
@tool(name="abb.now")
def _now_iso() -> str:
    return _now().isoformat()


@tool(name="abb.random")
def _random_float() -> float:
    return random.random()


def now() -> dt.datetime:
    """The current UTC time, recorded as a tool call so that replays see the same value."""
    return dt.datetime.fromisoformat(_now_iso())


def random_float() -> float:
    """A random float in [0, 1), recorded as a tool call so that replays see the same value."""
    return float(_random_float())

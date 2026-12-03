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
import secrets
import threading
import traceback
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from typing import Any, Literal, TypeVar, cast, overload

from agentblackbox import semconv as sc
from agentblackbox.config import get_config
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
    """Record calls to a tool function as ``execute_tool`` steps (arguments and result)."""

    def decorate(f: F) -> F:
        tool_name = name or f.__name__

        @contextmanager
        def enter(arguments: dict[str, Any]) -> Iterator[Span]:
            span = start_span(f"execute_tool {tool_name}", sc.Kind.EXECUTE_TOOL)
            span.set_attribute(sc.GEN_AI_TOOL_NAME, tool_name)
            span.set_attribute(sc.GEN_AI_TOOL_CALL_ARGUMENTS, arguments)
            with use_span(span):
                yield span

        def on_result(span: Span, result: Any) -> None:
            span.set_attribute(sc.GEN_AI_TOOL_CALL_RESULT, result)

        return _wrap(f, enter, on_result)

    return decorate(func) if func is not None else decorate

"""Stream wrapper shared by the LLM adapters: pass chunks through, record at the end."""

from __future__ import annotations

import inspect
from collections.abc import Callable
from typing import Any, Protocol

from agentblackbox import semconv as sc
from agentblackbox.cassette import args_digest
from agentblackbox.replay import current_replay, raise_recorded
from agentblackbox.tracing import Span, record_cache_key, use_span


class Accumulator(Protocol):
    def add(self, chunk: Any) -> None: ...
    def response(self) -> dict[str, Any]: ...


class StreamProxy:
    """Wraps a sync or async stream; records the span when iteration finishes."""

    def __init__(
        self,
        stream: Any,
        span: Span,
        accumulator: Accumulator,
        finish: Callable[[Span, dict[str, Any]], None],
    ) -> None:
        self._stream = stream
        self._span = span
        self._acc = accumulator
        self._finish = finish
        self._done = False

    def _complete(self, exc: BaseException | None = None) -> None:
        if self._done:
            return
        self._done = True
        if exc is not None:
            self._span.record_exception(exc)
        else:
            self._finish(self._span, self._acc.response())
        self._span.end()

    # sync iteration
    def __iter__(self) -> StreamProxy:
        return self

    def __next__(self) -> Any:
        try:
            chunk = next(self._stream)
        except StopIteration:
            self._complete()
            raise
        except BaseException as exc:
            self._complete(exc)
            raise
        self._acc.add(chunk)
        return chunk

    # async iteration
    def __aiter__(self) -> StreamProxy:
        return self

    async def __anext__(self) -> Any:
        try:
            chunk = await self._stream.__anext__()
        except StopAsyncIteration:
            self._complete()
            raise
        except BaseException as exc:
            self._complete(exc)
            raise
        self._acc.add(chunk)
        return chunk

    def __enter__(self) -> StreamProxy:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    async def __aenter__(self) -> StreamProxy:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    def close(self) -> None:
        close = getattr(self._stream, "close", None)
        if close:
            close()
        self._complete()

    async def aclose(self) -> None:
        close = getattr(self._stream, "close", None)
        if close:
            result = close()
            if inspect.isawaitable(result):
                await result
        self._complete()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)


WRAPPED_MARKER = "__agentblackbox_wrapped__"


async def _resolved(value: Any) -> Any:
    return value


def instrument_create(
    original: Callable[..., Any],
    *,
    api: str,
    is_async: bool,
    start: Callable[[dict[str, Any]], Span],
    finish: Callable[[Span, Any], None],
    accumulator_factory: Callable[[], Accumulator],
    build_response: Callable[[dict[str, Any]], Any],
    build_stream: Callable[[dict[str, Any], bool], Any],
) -> Callable[..., Any]:
    """Wrap a provider ``create`` method (sync or async, streaming or not) to record a span.

    In a ``full``-mode replay the recorded response is returned instead of calling the provider:
    ``build_response`` turns the raw recorded dict back into the SDK's response type, and
    ``build_stream(raw, is_async)`` synthesizes an equivalent stream for ``stream=True``.

    Outside a replay, async clients are detected from the return value (SDKs often hide
    coroutine functions behind sync decorators), so one wrapper serves both.
    """
    kind = sc.Kind.CHAT

    def on_value(span: Span, value: Any, streaming: bool) -> Any:
        if streaming:
            return StreamProxy(value, span, accumulator_factory(), finish)
        try:
            finish(span, value)
        finally:
            span.end()
        return value

    def create(*args: Any, **kwargs: Any) -> Any:
        session = current_replay()
        serving = session is not None and session.serves(kind)
        span = start(kwargs)
        if not span.recording and not serving:
            return original(*args, **kwargs)
        streaming = bool(kwargs.get("stream"))
        digest = args_digest(kind, api, kwargs)
        record_cache_key(span, kind, api, digest)
        span.set_attribute(sc.ABB_LLM_API, api)

        if session is not None and serving:
            entry, occurrence = session.lookup(kind, api, digest)
            try:
                with use_span(span, end_on_exit=False):
                    if entry is None:
                        session.handle_miss(kind, api, occurrence)
                        span.set_attribute(sc.ABB_REPLAY_SOURCE, "live")
                    else:
                        span.set_attribute(sc.ABB_REPLAY_SOURCE, "cassette")
                        if entry.error:
                            raise_recorded(entry.error)
                        raw = entry.response if isinstance(entry.response, dict) else {}
                        value = build_stream(raw, is_async) if streaming else build_response(raw)
            except BaseException:
                span.end()
                raise
            if entry is not None:
                result = on_value(span, value, streaming)
                return _resolved(result) if is_async else result

        try:
            with use_span(span, end_on_exit=False):
                result = original(*args, **kwargs)
        except BaseException:
            span.end()
            raise
        if not inspect.isawaitable(result):
            return on_value(span, result, streaming)

        async def finish_async() -> Any:
            try:
                value = await result
            except BaseException as exc:
                span.record_exception(exc)
                span.end()
                raise
            return on_value(span, value, streaming)

        return finish_async()

    setattr(create, WRAPPED_MARKER, True)
    return create


def is_async_resource(resource: Any) -> bool:
    """Whether an SDK resource (``client.chat.completions``) belongs to an async client."""
    return type(resource).__name__.startswith("Async")


def iterate(items: list[Any], is_async: bool) -> Any:
    """A sync iterator or an async generator over ``items`` (synthesized replay streams)."""
    if not is_async:
        return iter(items)

    async def agen() -> Any:
        for item in items:
            yield item

    return agen()

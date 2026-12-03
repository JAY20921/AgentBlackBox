"""AgentBlackBox SDK: a flight recorder for LLM agents.

import agentblackbox as abb

abb.configure(api_key="abb_...")          # or ABB_API_KEY / ABB_API_URL env vars
client = abb.wrap_openai(OpenAI())

@abb.tool
def search(query: str) -> list[str]: ...

@abb.trace                                 # top-level call = one recorded run
def answer(question: str) -> str: ...
"""

from __future__ import annotations

from typing import TypeVar

__version__ = "0.1.0"

from agentblackbox.config import configure, flush, get_config, shutdown
from agentblackbox.exporter import HttpExporter, InMemoryExporter, NoopExporter
from agentblackbox.semconv import Kind
from agentblackbox.tracing import (
    RunHandle,
    Span,
    current_span,
    current_trace_id,
    run,
    start_run,
    start_span,
    step,
    tool,
    trace,
    use_span,
)

_C = TypeVar("_C")


def wrap_openai(client: _C, *, provider: str | None = None) -> _C:
    """Instrument an OpenAI-compatible client. See `agentblackbox.adapters.openai`."""
    from agentblackbox.adapters.openai import wrap_openai as _wrap

    return _wrap(client, provider=provider)


def wrap_anthropic(client: _C, *, provider: str = "anthropic") -> _C:
    """Instrument an Anthropic-compatible client. See `agentblackbox.adapters.anthropic`."""
    from agentblackbox.adapters.anthropic import wrap_anthropic as _wrap

    return _wrap(client, provider=provider)


__all__ = [
    "HttpExporter",
    "InMemoryExporter",
    "Kind",
    "NoopExporter",
    "RunHandle",
    "Span",
    "__version__",
    "configure",
    "current_span",
    "current_trace_id",
    "flush",
    "get_config",
    "run",
    "shutdown",
    "start_run",
    "start_span",
    "step",
    "tool",
    "trace",
    "use_span",
    "wrap_anthropic",
    "wrap_openai",
]

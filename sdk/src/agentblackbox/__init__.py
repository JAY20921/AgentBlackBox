"""AgentBlackBox SDK: a flight recorder for LLM agents.

import agentblackbox as abb

abb.configure(api_key="abb_...")          # or ABB_API_KEY / ABB_API_URL env vars
client = abb.wrap_openai(OpenAI())

@abb.tool
def search(query: str) -> list[str]: ...

@abb.trace                                 # top-level call = one recorded run
def answer(question: str) -> str: ...

with abb.replay(abb.Cassette.load("run.json"), mode="full"):   # deterministic replay
    answer("...")
"""

from __future__ import annotations

from typing import TypeVar

__version__ = "0.1.0"

from agentblackbox.cassette import (
    Cassette,
    CassetteEntry,
    clear_normalizers,
    normalizer,
    register_normalizer,
)
from agentblackbox.config import configure, flush, get_config, shutdown
from agentblackbox.exporter import HttpExporter, InMemoryExporter, NoopExporter
from agentblackbox.replay import (
    CassetteMiss,
    CassetteMissError,
    RecordedError,
    ReplaySession,
    ReplayStop,
    current_replay,
    replay,
)
from agentblackbox.semconv import Kind
from agentblackbox.tracing import (
    RunHandle,
    Span,
    current_span,
    current_trace_id,
    now,
    run,
    start_run,
    start_span,
    step,
    tool,
    trace,
    use_span,
)
from agentblackbox.tracing import random_float as random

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
    "Cassette",
    "CassetteEntry",
    "CassetteMiss",
    "CassetteMissError",
    "HttpExporter",
    "InMemoryExporter",
    "Kind",
    "NoopExporter",
    "RecordedError",
    "ReplaySession",
    "ReplayStop",
    "RunHandle",
    "Span",
    "__version__",
    "clear_normalizers",
    "configure",
    "current_replay",
    "current_span",
    "current_trace_id",
    "flush",
    "get_config",
    "normalizer",
    "now",
    "random",
    "register_normalizer",
    "replay",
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

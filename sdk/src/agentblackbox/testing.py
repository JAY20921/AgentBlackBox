"""Test helpers: capture spans in memory and inspect them."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from agentblackbox import config as _config
from agentblackbox.exporter import InMemoryExporter


@contextmanager
def capture_spans() -> Iterator[InMemoryExporter]:
    """Send every span to an in-memory exporter inside the block, then restore the old config."""
    previous = _config._config
    exporter = InMemoryExporter()
    _config.configure(exporter=exporter)
    try:
        yield exporter
    finally:
        _config._config = previous


def by_kind(spans: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    return [s for s in spans if s["kind"] == kind]


def root_of(spans: list[dict[str, Any]]) -> dict[str, Any]:
    """The single root span (no parent). Raises AssertionError otherwise."""
    roots = [s for s in spans if s["parent_span_id"] is None]
    if len(roots) != 1:
        raise AssertionError(f"expected exactly one root span, got {len(roots)}")
    return roots[0]

from __future__ import annotations

from collections.abc import Iterator

import pytest

import agentblackbox as abb
from agentblackbox.testing import capture_spans


@pytest.fixture
def exporter() -> Iterator[abb.InMemoryExporter]:
    """Route all spans to an in-memory exporter for the duration of a test."""
    with capture_spans() as mem:
        yield mem

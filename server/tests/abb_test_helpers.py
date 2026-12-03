"""Helpers shared by server tests (on pytest's ``pythonpath``, so tests can import them)."""

from __future__ import annotations

from dataclasses import dataclass

BOOTSTRAP_KEY = "abb_test_bootstrap_key_0123456789"


@dataclass
class TestProject:
    __test__ = False  # not a test class

    slug: str
    id: str
    key: str

    @property
    def auth(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.key}"}

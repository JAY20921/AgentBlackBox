from __future__ import annotations

import dataclasses
import datetime as dt
import enum
import json
import uuid
from typing import Any

from hypothesis import given
from hypothesis import strategies as st
from pydantic import BaseModel

from agentblackbox.serialize import to_jsonable, truncate


class Color(enum.Enum):
    RED = "red"


@dataclasses.dataclass
class Point:
    x: int
    y: int


class Model(BaseModel):
    name: str
    when: dt.datetime


class Opaque:
    def __repr__(self) -> str:
        return "<Opaque>"


def test_common_types() -> None:
    when = dt.datetime(2026, 1, 2, 3, 4, 5, tzinfo=dt.timezone.utc)
    uid = uuid.UUID(int=1)
    value: dict[Any, Any] = {
        "enum": Color.RED,
        "dc": Point(1, 2),
        "model": Model(name="m", when=when),
        "tuple": (1, 2),
        "set": {3},
        "bytes": b"abc",
        "uuid": uid,
        "nan": float("nan"),
        1: "int key",
        "opaque": Opaque(),
    }
    out = to_jsonable(value)
    assert out == {
        "enum": "red",
        "dc": {"x": 1, "y": 2},
        "model": {"name": "m", "when": "2026-01-02T03:04:05Z"},
        "tuple": [1, 2],
        "set": [3],
        "bytes": "<bytes len=3>",
        "uuid": str(uid),
        "nan": "nan",
        "1": "int key",
        "opaque": "<Opaque>",
    }
    json.dumps(out)


def test_truncation_and_depth_limit() -> None:
    assert truncate("abcdef", 3) == "abc…[truncated 3 chars]"
    assert truncate("abc", None) == "abc"
    nested: Any = "leaf"
    for _ in range(50):
        nested = [nested]
    out = to_jsonable(nested)
    json.dumps(out)
    assert "max depth" in json.dumps(out)


json_values = st.recursive(
    st.none()
    | st.booleans()
    | st.integers()
    | st.floats(allow_nan=False, allow_infinity=False)
    | st.text(),
    lambda children: st.lists(children) | st.dictionaries(st.text(), children),
    max_leaves=20,
)


@given(json_values)
def test_json_values_round_trip_unchanged(value: Any) -> None:
    assert to_jsonable(value) == value

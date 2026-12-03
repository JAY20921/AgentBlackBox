"""Convert arbitrary Python values into JSON-safe structures, with size limits."""

from __future__ import annotations

import dataclasses
import datetime as dt
import enum
import math
import uuid
from collections.abc import Mapping
from typing import Any

MAX_DEPTH = 32


def truncate(text: str, max_chars: int | None) -> str:
    if max_chars is None or len(text) <= max_chars:
        return text
    return f"{text[:max_chars]}…[truncated {len(text) - max_chars} chars]"


def to_jsonable(value: Any, max_chars: int | None = None, _depth: int = 0) -> Any:
    """Best-effort conversion to JSON-compatible data.

    Strings longer than ``max_chars`` are truncated (``None`` means no limit). Unknown objects
    fall back to ``repr``. Never raises.
    """
    if _depth > MAX_DEPTH:
        return "<max depth exceeded>"
    try:
        return _convert(value, max_chars, _depth)
    except Exception as exc:  # pragma: no cover - defensive: serialization must never raise
        return f"<unserializable {type(value).__name__}: {exc}>"


def _convert(value: Any, max_chars: int | None, depth: int) -> Any:
    if value is None or isinstance(value, bool | int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, str):
        return truncate(value, max_chars)
    if isinstance(value, enum.Enum):
        return to_jsonable(value.value, max_chars, depth + 1)
    if isinstance(value, dt.datetime | dt.date | dt.time):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, bytes | bytearray):
        return f"<bytes len={len(value)}>"
    if isinstance(value, Mapping):
        return {str(k): to_jsonable(v, max_chars, depth + 1) for k, v in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        return [to_jsonable(v, max_chars, depth + 1) for v in value]
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):  # pydantic v2 models (OpenAI/Anthropic responses, LangChain messages)
        try:
            dumped = model_dump(mode="json")
        except TypeError:
            dumped = model_dump()
        return to_jsonable(dumped, max_chars, depth + 1)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return to_jsonable(dataclasses.asdict(value), max_chars, depth + 1)
    return truncate(repr(value), max_chars)

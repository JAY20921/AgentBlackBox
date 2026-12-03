"""Cassettes: the recorded LLM and tool calls of a run, keyed deterministically for replay.

A call's **cache key** is ``kind:name:digest:occurrence``:

- ``kind`` is ``chat`` or ``execute_tool``;
- ``name`` is the tool name, or the client API for chat calls (``openai.chat.completions``);
- ``digest`` is a SHA-256 prefix of the canonical JSON of the (normalized) arguments;
- ``occurrence`` counts identical calls within the run (0 for the first, 1 for the second...).

Normalizers let you drop volatile arguments (timestamps, request ids) before hashing::

    @abb.normalizer("search")
    def _(args):
        return {k: v for k, v in args.items() if k != "now"}
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from agentblackbox import semconv as sc
from agentblackbox.serialize import to_jsonable

CASSETTE_VERSION = 1
DIGEST_CHARS = 16

Normalizer = Callable[[Any], Any]

# Chat request keys that do not change what the model returns.
CHAT_TRANSPORT_KEYS = frozenset(
    {"stream", "stream_options", "timeout", "extra_headers", "extra_query"}
)

_normalizers: dict[tuple[str, str], Normalizer] = {}
_normalizers_lock = threading.Lock()


# ------------------------------------------------------------------ keys
def canonical_json(value: Any) -> str:
    """Stable JSON: sorted keys, no whitespace, JSON-safe values."""
    return json.dumps(to_jsonable(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def register_normalizer(name: str, fn: Normalizer, *, kind: str = sc.Kind.EXECUTE_TOOL) -> None:
    """Transform the arguments of ``name`` calls before hashing (recording *and* replay).

    ``fn`` receives the JSON form of the arguments and returns a replacement.
    """
    with _normalizers_lock:
        _normalizers[(kind, name)] = fn


def normalizer(
    name: str, *, kind: str = sc.Kind.EXECUTE_TOOL
) -> Callable[[Normalizer], Normalizer]:
    """Decorator form of `register_normalizer`."""

    def decorate(fn: Normalizer) -> Normalizer:
        register_normalizer(name, fn, kind=kind)
        return fn

    return decorate


def clear_normalizers() -> None:
    with _normalizers_lock:
        _normalizers.clear()


def normalize(kind: str, name: str, args: Any) -> Any:
    data = to_jsonable(args)
    if kind == sc.Kind.CHAT and isinstance(data, dict):
        data = {k: v for k, v in data.items() if k not in CHAT_TRANSPORT_KEYS}
    fn = _normalizers.get((kind, name))
    if fn is not None:
        data = to_jsonable(fn(data))
    return data


def args_digest(kind: str, name: str, args: Any) -> str:
    payload = canonical_json(normalize(kind, name, args)).encode()
    return hashlib.sha256(payload).hexdigest()[:DIGEST_CHARS]


def format_key(kind: str, name: str, digest: str, occurrence: int) -> str:
    return f"{kind}:{name}:{digest}:{occurrence}"


def digest_of_key(key: str | None) -> str | None:
    """The digest part of a cache key (``None`` if the key is missing or malformed)."""
    if not key:
        return None
    parts = key.rsplit(":", 2)
    return parts[1] if len(parts) == 3 else None


class OccurrenceCounter:
    """Counts identical calls: the n-th call with the same key gets occurrence n."""

    def __init__(self) -> None:
        self._counts: dict[tuple[str, str, str], int] = {}
        self._lock = threading.Lock()

    def next(self, kind: str, name: str, digest: str) -> int:
        key = (kind, name, digest)
        with self._lock:
            value = self._counts.get(key, 0)
            self._counts[key] = value + 1
            return value


# ------------------------------------------------------------------ cassette
@dataclass(frozen=True)
class CassetteEntry:
    """One recorded call. For tools: arguments and result. For chat: raw request and response."""

    seq: int
    kind: str
    name: str
    request: Any
    response: Any = None
    error: dict[str, Any] | None = None
    cache_key: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CassetteEntry:
        return cls(
            seq=int(data["seq"]),
            kind=str(data["kind"]),
            name=str(data["name"]),
            request=data.get("request"),
            response=data.get("response"),
            error=data.get("error"),
            cache_key=data.get("cache_key"),
        )


CHAT_APIS = {"anthropic": "anthropic.messages"}
DEFAULT_CHAT_API = "openai.chat.completions"


def entry_from_step(
    *,
    seq: int,
    kind: str,
    attributes: dict[str, Any],
    tool_arguments: Any = None,
    tool_result: Any = None,
    error: dict[str, Any] | None = None,
) -> CassetteEntry | None:
    """The cassette entry for a recorded step, or ``None`` if the step cannot be served."""
    if kind == sc.Kind.CHAT:
        request = attributes.get(sc.ABB_LLM_REQUEST)
        if not isinstance(request, dict):
            return None
        api = attributes.get(sc.ABB_LLM_API) or CHAT_APIS.get(
            str(attributes.get(sc.GEN_AI_PROVIDER_NAME)), DEFAULT_CHAT_API
        )
        return CassetteEntry(
            seq=seq,
            kind=kind,
            name=str(api),
            request=request,
            response=attributes.get(sc.ABB_LLM_RESPONSE),
            error=error,
            cache_key=attributes.get(sc.ABB_CACHE_KEY),
        )
    if kind in (sc.Kind.EXECUTE_TOOL, sc.Kind.MCP_CALL):
        name = attributes.get(sc.GEN_AI_TOOL_NAME)
        if not name:
            return None
        return CassetteEntry(
            seq=seq,
            kind=kind,
            name=str(name),
            request=tool_arguments,
            response=tool_result,
            error=error,
            cache_key=attributes.get(sc.ABB_CACHE_KEY),
        )
    return None


@dataclass
class Cassette:
    """Everything needed to replay a run: its input and its recorded calls in step order."""

    entries: list[CassetteEntry] = field(default_factory=list)
    run_id: str | None = None
    trace_id: str | None = None
    name: str | None = None
    input: Any = None
    output: Any = None
    version: int = CASSETTE_VERSION

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Cassette:
        version = int(data.get("version", CASSETTE_VERSION))
        if version > CASSETTE_VERSION:
            raise ValueError(f"cassette version {version} is newer than this SDK supports")
        return cls(
            entries=sorted(
                (CassetteEntry.from_dict(e) for e in data.get("entries") or []),
                key=lambda e: e.seq,
            ),
            run_id=data.get("run_id"),
            trace_id=data.get("trace_id"),
            name=data.get("name"),
            input=data.get("input"),
            output=data.get("output"),
            version=version,
        )

    @classmethod
    def from_spans(cls, spans: list[dict[str, Any]], *, run_id: str | None = None) -> Cassette:
        """A cassette from wire spans of one run (for example from `capture_spans`)."""
        root = next((s for s in spans if s.get("parent_span_id") is None), None)
        entries = []
        for span in spans:
            attrs = span.get("attributes") or {}
            seq = attrs.get(sc.ABB_SEQ)
            if not isinstance(seq, int):
                continue
            entry = entry_from_step(
                seq=seq,
                kind=str(span.get("kind")),
                attributes=attrs,
                tool_arguments=attrs.get(sc.GEN_AI_TOOL_CALL_ARGUMENTS),
                tool_result=attrs.get(sc.GEN_AI_TOOL_CALL_RESULT),
                error=span.get("error"),
            )
            if entry is not None:
                entries.append(entry)
        root_attrs = (root or {}).get("attributes") or {}
        return cls(
            entries=sorted(entries, key=lambda e: e.seq),
            run_id=run_id,
            trace_id=(root or {}).get("trace_id"),
            name=(root or {}).get("name"),
            input=root_attrs.get(sc.ABB_INPUT),
            output=root_attrs.get(sc.ABB_OUTPUT),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "run_id": self.run_id,
            "trace_id": self.trace_id,
            "name": self.name,
            "input": self.input,
            "output": self.output,
            "entries": [asdict(e) for e in self.entries],
        }

    @classmethod
    def load(cls, path: str | Path) -> Cassette:
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))

    def save(self, path: str | Path) -> None:
        Path(path).write_text(
            json.dumps(self.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8"
        )

    def index(self) -> dict[tuple[str, str, str], list[CassetteEntry]]:
        """Entries grouped by ``(kind, name, digest)`` in step order, using current normalizers."""
        grouped: dict[tuple[str, str, str], list[CassetteEntry]] = {}
        for entry in self.entries:
            digest = args_digest(entry.kind, entry.name, entry.request)
            grouped.setdefault((entry.kind, entry.name, digest), []).append(entry)
        return grouped

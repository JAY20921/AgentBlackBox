"""Global SDK configuration."""

from __future__ import annotations

import atexit
import logging
import os
import threading
from dataclasses import dataclass

from agentblackbox.exporter import HttpExporter, NoopExporter, SpanExporter

logger = logging.getLogger("agentblackbox")

DEFAULT_API_URL = "http://localhost:8000"
DEFAULT_MAX_FIELD_CHARS = 100_000


@dataclass
class Config:
    exporter: SpanExporter
    service_name: str = "agent"
    max_field_chars: int | None = DEFAULT_MAX_FIELD_CHARS
    enabled: bool = True


_lock = threading.Lock()
_config: Config | None = None
_atexit_registered = False


def configure(
    *,
    api_url: str | None = None,
    api_key: str | None = None,
    exporter: SpanExporter | None = None,
    service_name: str = "agent",
    max_field_chars: int | None = DEFAULT_MAX_FIELD_CHARS,
    enabled: bool | None = None,
) -> Config:
    """Configure where traces go. Call once at startup.

    Falls back to the env vars ``ABB_API_URL``, ``ABB_API_KEY`` and ``ABB_ENABLED``. Without an API
    key or an explicit exporter, tracing still works but nothing is sent.
    """
    global _config, _atexit_registered
    if enabled is None:
        enabled = os.environ.get("ABB_ENABLED", "true").lower() not in {"0", "false", "no"}
    if exporter is None:
        key = api_key or os.environ.get("ABB_API_KEY")
        url = api_url or os.environ.get("ABB_API_URL") or DEFAULT_API_URL
        if key and enabled:
            exporter = HttpExporter(url, key, service_name=service_name)
        else:
            if enabled:
                logger.info("agentblackbox: no ABB_API_KEY set; traces will not be exported")
            exporter = NoopExporter()

    new = Config(
        exporter=exporter,
        service_name=service_name,
        max_field_chars=max_field_chars,
        enabled=enabled,
    )
    with _lock:
        old, _config = _config, new
        if not _atexit_registered:
            atexit.register(shutdown)
            _atexit_registered = True
    if old is not None and old.exporter is not exporter:
        old.exporter.shutdown()
    return new


def get_config() -> Config:
    """The active config, created from the environment on first use."""
    if _config is None:
        return configure()
    return _config


def flush(timeout: float = 5.0) -> bool:
    """Send everything buffered so far. Returns False on timeout."""
    return get_config().exporter.flush(timeout)


def shutdown(timeout: float = 5.0) -> None:
    if _config is not None:
        _config.exporter.shutdown(timeout)

"""Programmatic Alembic helpers (used by tests and `python -m abb_server.migrations`)."""

from __future__ import annotations

import sys
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy.engine import URL

from abb_server.config import get_settings

SERVER_DIR = Path(__file__).resolve().parent.parent


def alembic_config(db_url: URL | str | None = None) -> Config:
    cfg = Config(str(SERVER_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(SERVER_DIR / "alembic"))
    if db_url is not None:
        rendered = (
            db_url.render_as_string(hide_password=False) if isinstance(db_url, URL) else db_url
        )
        cfg.set_main_option("sqlalchemy.url", rendered.replace("%", "%%"))
    cfg.attributes["configure_logger"] = False
    return cfg


def upgrade_to_head(db_url: URL | str | None = None) -> None:
    command.upgrade(alembic_config(db_url or get_settings().database_url), "head")


if __name__ == "__main__":  # pragma: no cover
    upgrade_to_head()
    sys.exit(0)

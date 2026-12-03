"""Start an embedded Postgres 16 + pgvector (via `pgserver`) for Docker-less local development.

Usage:
    uv run python scripts/local_pg.py          # start (or reuse) and print the asyncpg URL
    uv run python scripts/local_pg.py --stop   # stop it

Data lives in ./.pgdata (gitignored). Creates database `abb` with the `vector` extension.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pgserver

DATA_DIR = Path(__file__).resolve().parent.parent / ".pgdata"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stop", action="store_true", help="stop the embedded server")
    args = parser.parse_args()

    DATA_DIR.mkdir(exist_ok=True)
    server = pgserver.get_server(DATA_DIR, cleanup_mode=None)
    if args.stop:
        server.cleanup()
        print("embedded postgres stopped")
        return 0

    exists = server.psql("SELECT 1 FROM pg_database WHERE datname = 'abb';")
    if "(1 row)" not in exists:
        server.psql("CREATE DATABASE abb;")
    uri = server.get_uri("abb")
    print(uri.replace("postgresql://", "postgresql+asyncpg://", 1))
    return 0


if __name__ == "__main__":
    sys.exit(main())

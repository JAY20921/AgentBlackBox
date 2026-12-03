"""Write the API's OpenAPI schema to web/lib/api/openapi.json (input for TS type generation).

    uv run python scripts/export_openapi.py && (cd web && npm run gen:api)

CI regenerates both files and fails if they differ from what is committed.
"""

from __future__ import annotations

import json
from pathlib import Path

from abb_server.config import Settings
from abb_server.main import create_app

OUT = Path(__file__).resolve().parent.parent / "web" / "lib" / "api" / "openapi.json"


def main() -> None:
    schema = create_app(Settings(env="test")).openapi()
    OUT.write_text(json.dumps(schema, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()

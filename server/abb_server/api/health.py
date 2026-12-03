"""Liveness and readiness probes."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from abb_server import __version__

router = APIRouter(tags=["health"])


class Health(BaseModel):
    status: Literal["ok"]
    version: str


class Readiness(BaseModel):
    status: Literal["ok", "unavailable"]
    database: bool
    pgvector: bool


@router.get("/healthz", response_model=Health)
async def healthz() -> Health:
    """Liveness: the process is up."""
    return Health(status="ok", version=__version__)


@router.get(
    "/readyz",
    response_model=Readiness,
    responses={status.HTTP_503_SERVICE_UNAVAILABLE: {"model": Readiness}},
)
async def readyz(request: Request, response: Response) -> Readiness:
    """Readiness: the database is reachable and the pgvector extension is installed."""
    engine: AsyncEngine = request.app.state.engine
    database = pgvector = False
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
            database = True
            found = await conn.scalar(
                text("SELECT count(*) FROM pg_extension WHERE extname = 'vector'")
            )
            pgvector = bool(found)
    except Exception:
        pass
    ok = database and pgvector
    if not ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return Readiness(status="ok" if ok else "unavailable", database=database, pgvector=pgvector)

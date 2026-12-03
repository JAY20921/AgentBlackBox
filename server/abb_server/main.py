"""FastAPI application factory."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from abb_server import __version__
from abb_server.api.health import router as health_router
from abb_server.api.jobs import router as jobs_router
from abb_server.api.projects import router as projects_router
from abb_server.api.replay import router as replay_router
from abb_server.api.runs import router as runs_router
from abb_server.api.traces import router as traces_router
from abb_server.config import Settings, get_settings
from abb_server.db import make_engine, make_sessionmaker
from abb_server.services.projects import bootstrap

logger = logging.getLogger("abb_server")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = make_engine(settings.database_url)
        app.state.engine = engine
        app.state.sessionmaker = make_sessionmaker(engine)
        try:
            await bootstrap(app.state.sessionmaker, settings.bootstrap_api_key)
        except Exception:
            # The API still starts (and /readyz reports the problem) if the DB is unavailable.
            logger.exception("startup bootstrap failed; is the database migrated?")
        try:
            yield
        finally:
            await engine.dispose()

    app = FastAPI(
        title="AgentBlackBox API",
        version=__version__,
        description="Flight recorder and debugger for LLM agents.",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(health_router)
    app.include_router(traces_router)
    app.include_router(runs_router)
    app.include_router(projects_router)
    app.include_router(replay_router)
    app.include_router(jobs_router)
    return app


app = create_app()

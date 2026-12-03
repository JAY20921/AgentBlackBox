"""Project API keys: generation, hashing and request authentication.

Keys look like ``abb_<43 url-safe chars>``. Only a SHA-256 hash is stored (keys are high-entropy
random secrets, so a fast hash is enough). The first 12 characters are kept as a display prefix.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import secrets
from typing import Annotated

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from abb_server.deps import SessionDep
from abb_server.models import ApiKey, Project

KEY_PREFIX = "abb_"
DISPLAY_PREFIX_LEN = 12
LAST_USED_RESOLUTION = dt.timedelta(minutes=1)


def hash_api_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def generate_api_key() -> str:
    return KEY_PREFIX + secrets.token_urlsafe(32)


def new_api_key_row(project_id: object, name: str, key: str | None = None) -> tuple[ApiKey, str]:
    """A new ApiKey row plus the plaintext key (shown to the user exactly once)."""
    plaintext = key or generate_api_key()
    row = ApiKey(
        project_id=project_id,
        name=name,
        prefix=plaintext[:DISPLAY_PREFIX_LEN],
        hashed_key=hash_api_key(plaintext),
    )
    return row, plaintext


def _extract_key(authorization: str | None, x_api_key: str | None) -> str | None:
    if x_api_key:
        return x_api_key.strip()
    if authorization:
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() == "bearer" and token.strip():
            return token.strip()
    return None


async def project_for_key(session: AsyncSession, key: str) -> Project | None:
    row = (
        await session.execute(
            select(ApiKey, Project)
            .join(Project, Project.id == ApiKey.project_id)
            .where(ApiKey.hashed_key == hash_api_key(key), ApiKey.revoked_at.is_(None))
        )
    ).first()
    if row is None:
        return None
    api_key, project = row
    now = dt.datetime.now(dt.UTC)
    if api_key.last_used_at is None or now - api_key.last_used_at > LAST_USED_RESOLUTION:
        api_key.last_used_at = now
        await session.commit()
    return project


async def require_project(
    session: SessionDep,
    authorization: Annotated[str | None, Header()] = None,
    x_api_key: Annotated[str | None, Header()] = None,
) -> Project:
    """Authenticate an SDK request by API key and return its project."""
    key = _extract_key(authorization, x_api_key)
    if key is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Missing API key: send 'Authorization: Bearer abb_...'",
            headers={"WWW-Authenticate": "Bearer"},
        )
    project = await project_for_key(session, key)
    if project is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Invalid or revoked API key",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return project


AuthenticatedProject = Annotated[Project, Depends(require_project)]

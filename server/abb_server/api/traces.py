from __future__ import annotations

from fastapi import APIRouter, status

from abb_server.auth import AuthenticatedProject
from abb_server.deps import SessionDep
from abb_server.schemas.traces import IngestResponse, TraceBatch
from abb_server.services.ingest import ingest_batch

router = APIRouter(prefix="/v1", tags=["ingest"])


@router.post(
    "/traces",
    response_model=IngestResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Ingest a batch of spans (idempotent per span_id)",
)
async def post_traces(
    batch: TraceBatch, project: AuthenticatedProject, session: SessionDep
) -> IngestResponse:
    result = await ingest_batch(session, project.id, batch)
    return IngestResponse(
        accepted=result.accepted, duplicates=result.duplicates, run_ids=result.run_ids
    )

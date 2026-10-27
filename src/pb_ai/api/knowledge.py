"""POST /v1/knowledge/ingest — ingest or re-embed a Pure Bullion content item."""

import datetime as dt
import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from pb_ai.api.deps import ContainerDep, require_service_token
from pb_ai.rag.service import ContentType, IngestItem

router = APIRouter(
    prefix="/v1/knowledge",
    tags=["knowledge"],
    dependencies=[Depends(require_service_token)],
)


class IngestRequest(BaseModel):
    source_id: str = Field(min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=300)
    content_type: ContentType
    content: str = Field(min_length=1, max_length=500_000)
    url: str | None = Field(default=None, max_length=1000)
    published_at: dt.datetime | None = None
    force: bool = False


class IngestOut(BaseModel):
    source_id: str
    document_id: uuid.UUID | None
    chunks: int
    unchanged: bool


@router.post("/ingest")
async def ingest(body: IngestRequest, container: ContainerDep) -> IngestOut:
    result = await container.knowledge().ingest(
        IngestItem(
            source_id=body.source_id,
            title=body.title,
            content_type=body.content_type,
            content=body.content,
            url=body.url,
            published_at=body.published_at,
        ),
        force=body.force,
    )
    return IngestOut(
        source_id=body.source_id,
        document_id=result.document_id,
        chunks=result.chunks,
        unchanged=result.unchanged,
    )

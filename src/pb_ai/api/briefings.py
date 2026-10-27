"""POST /v1/briefings/generate — create a briefing DRAFT for admin approval (internal/admin)."""

import datetime as dt
import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from pb_ai.api.deps import ContainerDep, require_service_token
from pb_ai.content.briefings import BriefingSection, BriefingType
from pb_ai.core import compliance

router = APIRouter(
    prefix="/v1/briefings",
    tags=["briefings"],
    dependencies=[Depends(require_service_token)],
)


class GenerateBriefingRequest(BaseModel):
    briefing_type: BriefingType


class BriefingDraftOut(BaseModel):
    id: uuid.UUID
    briefing_type: BriefingType
    date: dt.date
    status: str  # "draft" | "needs_review" — never published here
    title: str
    summary: str
    sections: list[BriefingSection]
    tickers_mentioned: list[str]
    data_gaps: list[str]
    markdown: str
    disclaimer: str
    guardrail_flags: list[str]
    model: str
    prompt_version: str


@router.post("/generate", status_code=201)
async def generate_briefing(
    body: GenerateBriefingRequest, container: ContainerDep
) -> BriefingDraftOut:
    draft = await container.briefings().generate(body.briefing_type)
    return BriefingDraftOut(
        id=draft.id,
        briefing_type=draft.briefing_type,
        date=draft.date,
        status=draft.status,
        title=draft.output.title,
        summary=draft.output.summary,
        sections=draft.output.sections,
        tickers_mentioned=draft.output.tickers_mentioned,
        data_gaps=sorted({*draft.output.data_gaps, *draft.input_gaps}),
        markdown=draft.markdown,
        disclaimer=compliance.DISCLAIMER,
        guardrail_flags=draft.flags,
        model=draft.model,
        prompt_version=draft.prompt_version,
    )

"""POST /v1/signals/rationale — plain-English rationale for a published signal."""

import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from pb_ai.api.deps import ContainerDep, require_service_token

router = APIRouter(
    prefix="/v1/signals",
    tags=["signals"],
    dependencies=[Depends(require_service_token)],
)


class RationaleRequest(BaseModel):
    signal_id: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9\-_]+$")


class RationaleOut(BaseModel):
    id: uuid.UUID
    signal_id: str
    rationale: str
    sms_line: str
    disclaimer: str
    model: str
    prompt_version: str


@router.post("/rationale")
async def signal_rationale(body: RationaleRequest, container: ContainerDep) -> RationaleOut:
    result = await container.rationales().generate(body.signal_id)
    return RationaleOut(
        id=result.id,
        signal_id=result.signal_id,
        rationale=result.rationale,
        sms_line=result.sms_line,
        disclaimer=result.disclaimer,
        model=result.model,
        prompt_version=result.prompt_version,
    )

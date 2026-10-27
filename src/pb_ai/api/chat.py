"""POST /v1/chat (SSE) and GET /v1/chat/conversations/{id}."""

import datetime as dt
import uuid

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from pb_ai.api.deps import CallerDep, ContainerDep
from pb_ai.core.rate_limit import enforce_chat_limit

router = APIRouter(prefix="/v1/chat", tags=["chat"])


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=8_000)
    conversation_id: uuid.UUID | None = None


class MessageOut(BaseModel):
    id: int | None
    role: str
    content: str
    tools_used: list[str]
    created_at: dt.datetime | None


class ConversationOut(BaseModel):
    conversation_id: uuid.UUID
    messages: list[MessageOut]


@router.post(
    "",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def chat(body: ChatRequest, caller: CallerDep, container: ContainerDep) -> StreamingResponse:
    service = container.chat()
    message = body.message.strip()[: container.settings.assistant_max_message_chars]
    if body.conversation_id is not None:
        await service.check_access(caller, body.conversation_id)
    await enforce_chat_limit(container.rate_limiter, container.settings, caller)
    return StreamingResponse(
        service.stream(caller, body.conversation_id, message),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/conversations/{conversation_id}")
async def get_conversation(
    conversation_id: uuid.UUID, caller: CallerDep, container: ContainerDep
) -> ConversationOut:
    records = await container.chat().history(caller, conversation_id)
    return ConversationOut(
        conversation_id=conversation_id,
        messages=[
            MessageOut(
                id=r.id,
                role=r.role,
                content=r.content,
                tools_used=[str(c.get("name")) for c in r.tool_calls or []],
                created_at=r.created_at,
            )
            for r in records
            if r.content
        ],
    )

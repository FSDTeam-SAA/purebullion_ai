"""Chat turn orchestration: conversation ownership, history, SSE events, audit logging.

SSE events: `meta` {conversation_id} → `token` {text, html}* / `tool_call` {name, status}* →
optional `replace` {text, html} → `done` {conversation_id, message_id, replaced, usage};
or `error` {code, message}. Every turn is written to the append-only audit log, including
failed and interrupted ones.
"""

import json
import uuid
from collections.abc import AsyncIterator
from dataclasses import replace
from html import escape
from typing import Any
from zoneinfo import ZoneInfo

import anyio

from pb_ai.assistant.agent import (
    ResearchAssistant,
    TokenEvent,
    ToolEvent,
    TurnComplete,
    TurnResult,
)
from pb_ai.assistant.reply_format import render_reply
from pb_ai.assistant.tools.base import KnowledgeSearcher, ToolContext
from pb_ai.config import Settings
from pb_ai.core import compliance
from pb_ai.core.auth import Caller
from pb_ai.core.clock import utcnow
from pb_ai.core.errors import NotFoundError, PBError
from pb_ai.core.logging import get_logger
from pb_ai.db.repositories import ConversationRepository, MessageRecord
from pb_ai.providers.backend_client import BackendDataClient
from pb_ai.providers.llm import ChatMessage

log = get_logger(__name__)

PROMPT_NAME = "assistant_system"


def sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


class ChatService:
    def __init__(
        self,
        assistant: ResearchAssistant,
        conversations: ConversationRepository,
        backend: BackendDataClient,
        knowledge: KnowledgeSearcher,
        settings: Settings,
    ) -> None:
        self._assistant = assistant
        self._repo = conversations
        self._backend = backend
        self._knowledge = knowledge
        self._settings = settings

    async def check_access(self, caller: Caller, conversation_id: uuid.UUID) -> None:
        # Same 404 for "missing" and "someone else's", so ids can't be probed.
        if await self._repo.conversation_owner(conversation_id) != caller.user_id:
            raise NotFoundError("Conversation not found")

    async def history(self, caller: Caller, conversation_id: uuid.UUID) -> list[MessageRecord]:
        await self.check_access(caller, conversation_id)
        return await self._read_history(conversation_id)

    async def stream(
        self, caller: Caller, conversation_id: uuid.UUID | None, message: str
    ) -> AsyncIterator[str]:
        if conversation_id is None:
            conversation_id = await self._repo.create_conversation(caller.user_id)
            history: list[ChatMessage] = []
        else:
            history = await self._load_history(conversation_id)

        await self._repo.append_message(
            MessageRecord(conversation_id, caller.user_id, "user", message)
        )
        yield sse("meta", {"conversation_id": str(conversation_id)})

        model = self._settings.model_for_tier(caller.tier)
        ctx = ToolContext(
            self._backend, self._knowledge, utcnow(), ZoneInfo(self._settings.market_timezone)
        )
        streamed: list[str] = []
        preview_sent = False
        stored = False
        try:
            async for event in self._assistant.run(
                user_message=message, history=history, tier=caller.tier, model=model, ctx=ctx
            ):
                if isinstance(event, TokenEvent):
                    streamed.append(event.text)
                    if event.display_delta:
                        preview_sent = True
                        yield sse(
                            "token",
                            {
                                "text": event.display_delta,
                                "html": escape(event.display_delta).replace("\n", "<br>"),
                            },
                        )
                elif isinstance(event, ToolEvent):
                    yield sse("tool_call", {"name": event.name, "status": event.status})
                elif isinstance(event, TurnComplete):
                    message_id = await self._store(caller, conversation_id, event.result)
                    stored = True
                    reply = render_reply(event.result.content)
                    yield sse(
                        "replace" if preview_sent or event.result.replaced else "token",
                        {"text": reply.text, "html": reply.html},
                    )
                    log.info(
                        "chat_turn",
                        conversation_id=str(conversation_id),
                        tools=len(event.result.tool_calls),
                        flags=len(event.result.flags),
                        replaced=event.result.replaced,
                    )
                    yield sse(
                        "done",
                        {
                            "conversation_id": str(conversation_id),
                            "message_id": message_id,
                            "replaced": event.result.replaced,
                            "usage": {
                                "input_tokens": event.result.usage.input_tokens,
                                "output_tokens": event.result.usage.output_tokens,
                            },
                        },
                    )
        except PBError as exc:
            await self._store_failure(caller, conversation_id, model, streamed, f"error:{exc.code}")
            stored = True
            yield sse("error", {"code": exc.code, "message": exc.message})
        except Exception as exc:
            log.exception("chat_turn_crashed", error=type(exc).__name__)
            await self._store_failure(caller, conversation_id, model, streamed, "error:INTERNAL")
            stored = True
            yield sse("error", {"code": "INTERNAL_ERROR", "message": "Something went wrong"})
        finally:
            if not stored:  # client disconnected mid-stream
                with anyio.CancelScope(shield=True):
                    await self._store_failure(
                        caller, conversation_id, model, streamed, "incomplete:client_disconnected"
                    )

    async def _load_history(self, conversation_id: uuid.UUID) -> list[ChatMessage]:
        records = await self._read_history(
            conversation_id, last=self._settings.assistant_history_messages
        )
        return [
            ChatMessage("user" if r.role == "user" else "assistant", r.content)
            for r in records
            if r.role in ("user", "assistant") and r.content
        ]

    async def _read_history(
        self, conversation_id: uuid.UUID, *, last: int | None = None
    ) -> list[MessageRecord]:
        records = await self._repo.list_messages(conversation_id, last=last)
        return [
            replace(record, content=compliance.strip_disclaimer(record.content))
            if record.role == "assistant" and record.disclaimer_version
            else record
            for record in records
        ]

    async def _store(self, caller: Caller, conversation_id: uuid.UUID, result: TurnResult) -> int:
        return await self._repo.append_message(
            MessageRecord(
                conversation_id=conversation_id,
                user_id=caller.user_id,
                role="assistant",
                content=result.content,
                model_output=result.model_output,
                tool_calls=result.tool_calls,
                tool_results=result.tool_results,
                model=result.model,
                prompt_name=PROMPT_NAME,
                prompt_version=self._assistant.prompt_version,
                input_tokens=result.usage.input_tokens,
                output_tokens=result.usage.output_tokens,
                guardrail_flags=result.flags,
            )
        )

    async def _store_failure(
        self,
        caller: Caller,
        conversation_id: uuid.UUID,
        model: str,
        streamed: list[str],
        flag: str,
    ) -> None:
        try:
            await self._repo.append_message(
                MessageRecord(
                    conversation_id=conversation_id,
                    user_id=caller.user_id,
                    role="assistant",
                    content="",
                    model_output="".join(streamed) or None,
                    model=model,
                    prompt_name=PROMPT_NAME,
                    prompt_version=self._assistant.prompt_version,
                    guardrail_flags=[flag],
                )
            )
        except Exception as exc:
            log.error("audit_write_failed", error=type(exc).__name__)

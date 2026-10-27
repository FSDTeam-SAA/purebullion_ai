"""Repositories. Interfaces + PostgreSQL implementations + in-memory versions for tests.

The message (audit) repository deliberately has no update or delete methods.
"""

import datetime as dt
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Protocol

from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from pb_ai.assistant.tools.base import KnowledgeHit
from pb_ai.core.clock import utcnow
from pb_ai.db.models import (
    ContentItem,
    Conversation,
    KnowledgeChunk,
    KnowledgeDocument,
    Message,
)

# ─── Records ─────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class MessageRecord:
    conversation_id: uuid.UUID
    user_id: str
    role: str  # "user" | "assistant"
    content: str
    model_output: str | None = None
    tool_calls: list[dict[str, Any]] | None = None
    tool_results: list[dict[str, Any]] | None = None
    model: str | None = None
    prompt_name: str | None = None
    prompt_version: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    guardrail_flags: list[str] | None = None
    disclaimer_version: str | None = None
    id: int | None = None
    created_at: dt.datetime | None = None


@dataclass(frozen=True)
class ContentRecord:
    kind: str  # "briefing" | "signal_rationale"
    status: str  # "draft" | "needs_review"
    input_data: dict[str, Any]
    output_data: dict[str, Any] | None
    prompt_name: str
    prompt_version: str
    subtype: str | None = None
    reference_id: str | None = None
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    guardrail_flags: list[str] | None = None
    disclaimer_version: str | None = None


@dataclass(frozen=True)
class KnowledgeDocumentIn:
    source_id: str
    title: str
    content_type: str
    url: str | None
    content_hash: str
    published_at: dt.datetime | None


# ─── Interfaces ──────────────────────────────────────────────────────────


class ConversationRepository(Protocol):
    async def create_conversation(self, user_id: str) -> uuid.UUID: ...

    async def conversation_owner(self, conversation_id: uuid.UUID) -> str | None: ...

    async def append_message(self, record: MessageRecord) -> int: ...

    async def list_messages(
        self, conversation_id: uuid.UUID, *, last: int | None = None
    ) -> list[MessageRecord]: ...


class ContentRepository(Protocol):
    async def save(self, record: ContentRecord) -> uuid.UUID: ...


class KnowledgeRepository(Protocol):
    async def document_hash(self, source_id: str) -> str | None: ...

    async def replace_document(
        self, doc: KnowledgeDocumentIn, chunks: Sequence[tuple[str, list[float]]]
    ) -> uuid.UUID: ...

    async def search(self, embedding: list[float], limit: int) -> list[KnowledgeHit]: ...


# ─── PostgreSQL ──────────────────────────────────────────────────────────


class SqlConversationRepository:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def create_conversation(self, user_id: str) -> uuid.UUID:
        async with self._sessions.begin() as session:
            conv = Conversation(id=uuid.uuid4(), user_id=user_id)
            session.add(conv)
        return conv.id

    async def conversation_owner(self, conversation_id: uuid.UUID) -> str | None:
        async with self._sessions() as session:
            result = await session.scalar(
                select(Conversation.user_id).where(Conversation.id == conversation_id)
            )
            return result

    async def append_message(self, record: MessageRecord) -> int:
        async with self._sessions.begin() as session:
            row = Message(
                conversation_id=record.conversation_id,
                user_id=record.user_id,
                role=record.role,
                content=record.content,
                model_output=record.model_output,
                tool_calls=record.tool_calls,
                tool_results=record.tool_results,
                model=record.model,
                prompt_name=record.prompt_name,
                prompt_version=record.prompt_version,
                input_tokens=record.input_tokens,
                output_tokens=record.output_tokens,
                guardrail_flags=record.guardrail_flags,
                disclaimer_version=record.disclaimer_version,
            )
            session.add(row)
            await session.flush()
            return row.id

    async def list_messages(
        self, conversation_id: uuid.UUID, *, last: int | None = None
    ) -> list[MessageRecord]:
        query = (
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.id.desc())
        )
        if last is not None:
            query = query.limit(last)
        async with self._sessions() as session:
            rows = (await session.scalars(query)).all()
        return [_message_record(r) for r in reversed(rows)]


def _message_record(row: Message) -> MessageRecord:
    return MessageRecord(
        id=row.id,
        conversation_id=row.conversation_id,
        user_id=row.user_id,
        role=row.role,
        content=row.content,
        model_output=row.model_output,
        tool_calls=row.tool_calls,
        tool_results=row.tool_results,
        model=row.model,
        prompt_name=row.prompt_name,
        prompt_version=row.prompt_version,
        input_tokens=row.input_tokens,
        output_tokens=row.output_tokens,
        guardrail_flags=row.guardrail_flags,
        disclaimer_version=row.disclaimer_version,
        created_at=row.created_at,
    )


class SqlContentRepository:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def save(self, record: ContentRecord) -> uuid.UUID:
        async with self._sessions.begin() as session:
            row = ContentItem(
                id=uuid.uuid4(),
                kind=record.kind,
                subtype=record.subtype,
                reference_id=record.reference_id,
                status=record.status,
                input_data=record.input_data,
                output_data=record.output_data,
                model=record.model,
                prompt_name=record.prompt_name,
                prompt_version=record.prompt_version,
                input_tokens=record.input_tokens,
                output_tokens=record.output_tokens,
                guardrail_flags=record.guardrail_flags,
                disclaimer_version=record.disclaimer_version,
            )
            session.add(row)
        return row.id


class SqlKnowledgeRepository:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def document_hash(self, source_id: str) -> str | None:
        async with self._sessions() as session:
            result = await session.scalar(
                select(KnowledgeDocument.content_hash).where(
                    KnowledgeDocument.source_id == source_id
                )
            )
            return result

    async def replace_document(
        self, doc: KnowledgeDocumentIn, chunks: Sequence[tuple[str, list[float]]]
    ) -> uuid.UUID:
        async with self._sessions.begin() as session:
            existing = await session.scalar(
                select(KnowledgeDocument).where(KnowledgeDocument.source_id == doc.source_id)
            )
            if existing is None:
                existing = KnowledgeDocument(id=uuid.uuid4(), source_id=doc.source_id)
                session.add(existing)
            existing.title = doc.title
            existing.content_type = doc.content_type
            existing.url = doc.url
            existing.content_hash = doc.content_hash
            existing.published_at = doc.published_at
            existing.updated_at = utcnow()
            await session.flush()
            await session.execute(
                delete(KnowledgeChunk).where(KnowledgeChunk.document_id == existing.id)
            )
            session.add_all(
                KnowledgeChunk(
                    document_id=existing.id, chunk_index=i, content=content, embedding=vector
                )
                for i, (content, vector) in enumerate(chunks)
            )
            return existing.id

    async def search(self, embedding: list[float], limit: int) -> list[KnowledgeHit]:
        distance = KnowledgeChunk.embedding.cosine_distance(embedding).label("distance")
        query = (
            select(KnowledgeChunk.content, KnowledgeDocument, distance)
            .join(KnowledgeDocument, KnowledgeDocument.id == KnowledgeChunk.document_id)
            .order_by(distance)
            .limit(limit)
        )
        async with self._sessions() as session:
            rows = (await session.execute(query)).all()
        return [
            KnowledgeHit(
                title=doc.title,
                content_type=doc.content_type,
                url=doc.url,
                excerpt=content,
                score=1.0 - float(dist),
            )
            for content, doc, dist in rows
        ]


async def ping_database(sessions: async_sessionmaker[AsyncSession]) -> bool:
    async with sessions() as session:
        await session.execute(text("SELECT 1"))
    return True


# ─── In-memory (tests, LLM_PROVIDER=fake local runs) ─────────────────────


@dataclass
class InMemoryConversationRepository:
    owners: dict[uuid.UUID, str] = field(default_factory=dict)
    messages: list[MessageRecord] = field(default_factory=list)

    async def create_conversation(self, user_id: str) -> uuid.UUID:
        conv_id = uuid.uuid4()
        self.owners[conv_id] = user_id
        return conv_id

    async def conversation_owner(self, conversation_id: uuid.UUID) -> str | None:
        return self.owners.get(conversation_id)

    async def append_message(self, record: MessageRecord) -> int:
        stored = replace(record, id=len(self.messages) + 1, created_at=utcnow())
        self.messages.append(stored)
        return len(self.messages)

    async def list_messages(
        self, conversation_id: uuid.UUID, *, last: int | None = None
    ) -> list[MessageRecord]:
        rows = [m for m in self.messages if m.conversation_id == conversation_id]
        return rows[-last:] if last else rows


@dataclass
class InMemoryContentRepository:
    items: dict[uuid.UUID, ContentRecord] = field(default_factory=dict)

    async def save(self, record: ContentRecord) -> uuid.UUID:
        item_id = uuid.uuid4()
        self.items[item_id] = record
        return item_id


@dataclass
class InMemoryKnowledgeRepository:
    documents: dict[str, KnowledgeDocumentIn] = field(default_factory=dict)
    chunks: dict[str, list[tuple[str, list[float]]]] = field(default_factory=dict)
    ids: dict[str, uuid.UUID] = field(default_factory=dict)

    async def document_hash(self, source_id: str) -> str | None:
        doc = self.documents.get(source_id)
        return doc.content_hash if doc else None

    async def replace_document(
        self, doc: KnowledgeDocumentIn, chunks: Sequence[tuple[str, list[float]]]
    ) -> uuid.UUID:
        self.documents[doc.source_id] = doc
        self.chunks[doc.source_id] = list(chunks)
        return self.ids.setdefault(doc.source_id, uuid.uuid4())

    async def search(self, embedding: list[float], limit: int) -> list[KnowledgeHit]:
        scored: list[KnowledgeHit] = []
        for source_id, chunks in self.chunks.items():
            doc = self.documents[source_id]
            for content, vector in chunks:
                score = sum(a * b for a, b in zip(embedding, vector, strict=False))
                scored.append(KnowledgeHit(doc.title, doc.content_type, doc.url, content, score))
        return sorted(scored, key=lambda h: h.score, reverse=True)[:limit]

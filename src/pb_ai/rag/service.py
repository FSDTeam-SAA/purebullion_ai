"""Knowledge base: ingest (chunk → embed → store) and retrieval."""

import datetime as dt
import hashlib
import uuid
from dataclasses import dataclass
from typing import Literal

from pb_ai.assistant.tools.base import KnowledgeHit
from pb_ai.config import Settings
from pb_ai.core.errors import DataUnavailableError, InvalidRequestError, PBError
from pb_ai.core.logging import get_logger
from pb_ai.db.repositories import KnowledgeDocumentIn, KnowledgeRepository
from pb_ai.providers.embeddings import EmbeddingProvider
from pb_ai.rag.chunking import chunk_text

log = get_logger(__name__)

ContentType = Literal["commentary", "methodology", "education"]


@dataclass(frozen=True)
class IngestItem:
    source_id: str
    title: str
    content_type: ContentType
    content: str
    url: str | None = None
    published_at: dt.datetime | None = None


@dataclass(frozen=True)
class IngestResult:
    document_id: uuid.UUID | None
    chunks: int
    unchanged: bool


class KnowledgeService:
    def __init__(
        self, repo: KnowledgeRepository, embeddings: EmbeddingProvider, settings: Settings
    ) -> None:
        self._repo = repo
        self._embeddings = embeddings
        self._settings = settings

    async def ingest(self, item: IngestItem, *, force: bool = False) -> IngestResult:
        content_hash = hashlib.sha256(
            f"{item.title}\n{item.content_type}\n{item.content}".encode()
        ).hexdigest()
        if not force and await self._repo.document_hash(item.source_id) == content_hash:
            return IngestResult(document_id=None, chunks=0, unchanged=True)

        chunks = chunk_text(
            item.content,
            max_chars=self._settings.rag_chunk_chars,
            overlap_chars=self._settings.rag_chunk_overlap_chars,
        )
        if not chunks:
            raise InvalidRequestError("content is empty")
        vectors = await self._embeddings.embed([f"{item.title}\n\n{c}" for c in chunks])
        doc = KnowledgeDocumentIn(
            source_id=item.source_id,
            title=item.title,
            content_type=item.content_type,
            url=item.url,
            content_hash=content_hash,
            published_at=item.published_at,
        )
        document_id = await self._repo.replace_document(
            doc, list(zip(chunks, vectors, strict=True))
        )
        log.info("knowledge_ingested", source_id=item.source_id, chunks=len(chunks))
        return IngestResult(document_id=document_id, chunks=len(chunks), unchanged=False)

    async def search(self, query: str, limit: int) -> list[KnowledgeHit]:
        try:
            [vector] = await self._embeddings.embed([query])
            return await self._repo.search(vector, limit)
        except PBError:
            raise
        except Exception as exc:
            log.warning("knowledge_search_failed", error=type(exc).__name__)
            raise DataUnavailableError("Knowledge base is currently unavailable") from exc

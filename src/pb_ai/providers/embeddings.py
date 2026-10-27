"""Embedding provider interface + OpenAI implementation."""

from collections.abc import Sequence
from typing import Protocol

import openai
from openai import AsyncOpenAI

from pb_ai.config import Settings
from pb_ai.core.errors import LLMError
from pb_ai.core.logging import get_logger

log = get_logger(__name__)

_BATCH = 64


class EmbeddingProvider(Protocol):
    @property
    def dimensions(self) -> int: ...

    async def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class OpenAIEmbeddingProvider:
    def __init__(self, client: AsyncOpenAI, model: str, dimensions: int) -> None:
        self._client = client
        self._model = model
        self._dimensions = dimensions

    @classmethod
    def from_settings(cls, settings: Settings) -> "OpenAIEmbeddingProvider":
        client = AsyncOpenAI(
            api_key=settings.openai_api_key.get_secret_value(),
            base_url=settings.openai_base_url,
            timeout=settings.llm_timeout_s,
        )
        return cls(client, settings.embedding_model, settings.embedding_dimensions)

    @property
    def dimensions(self) -> int:
        return self._dimensions

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), _BATCH):
            batch = list(texts[start : start + _BATCH])
            try:
                response = await self._client.embeddings.create(
                    model=self._model, input=batch, dimensions=self._dimensions
                )
            except openai.OpenAIError as exc:
                log.error("embedding_failed", error=type(exc).__name__)
                raise LLMError("Embedding service unavailable") from exc
            vectors.extend(item.embedding for item in sorted(response.data, key=lambda d: d.index))
        return vectors

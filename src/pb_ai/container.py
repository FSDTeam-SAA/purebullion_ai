"""Wires providers, repositories, and services. Tests build a Container from fakes."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

import httpx
from redis.asyncio import Redis

from pb_ai.assistant.agent import ResearchAssistant
from pb_ai.assistant.chat_service import ChatService
from pb_ai.assistant.registry import ToolRegistry, default_registry
from pb_ai.config import Settings
from pb_ai.content.briefings import BriefingService
from pb_ai.content.signal_rationale import SignalRationaleService
from pb_ai.core.rate_limit import RateLimiter, RedisRateLimiter
from pb_ai.db.models import EMBEDDING_DIMENSIONS
from pb_ai.db.repositories import (
    ContentRepository,
    ConversationRepository,
    KnowledgeRepository,
    SqlContentRepository,
    SqlConversationRepository,
    SqlKnowledgeRepository,
    ping_database,
)
from pb_ai.db.session import create_engine, create_sessionmaker
from pb_ai.prompts import load_prompt
from pb_ai.providers.backend_client import (
    BackendDataClient,
    HttpBackendDataClient,
    create_http_client,
)
from pb_ai.providers.cache import RedisCache
from pb_ai.providers.embeddings import EmbeddingProvider, OpenAIEmbeddingProvider
from pb_ai.providers.fakes import FakeEmbeddingProvider, FakeLLMProvider
from pb_ai.providers.llm import LLMProvider, OpenAIProvider
from pb_ai.rag.service import KnowledgeService

HealthCheck = Callable[[], Awaitable[bool]]
Closer = Callable[[], Awaitable[None]]


@dataclass
class Container:
    settings: Settings
    backend: BackendDataClient
    llm: LLMProvider
    embeddings: EmbeddingProvider
    conversations: ConversationRepository
    content: ContentRepository
    knowledge_repo: KnowledgeRepository
    rate_limiter: RateLimiter
    registry: ToolRegistry = field(default_factory=default_registry)
    health_checks: dict[str, HealthCheck] = field(default_factory=dict)
    closers: list[Closer] = field(default_factory=list)

    def knowledge(self) -> KnowledgeService:
        return KnowledgeService(self.knowledge_repo, self.embeddings, self.settings)

    def assistant(self) -> ResearchAssistant:
        return ResearchAssistant(
            self.llm,
            self.registry,
            load_prompt("assistant_system"),
            max_tool_rounds=self.settings.assistant_max_tool_rounds,
        )

    def chat(self) -> ChatService:
        return ChatService(
            self.assistant(), self.conversations, self.backend, self.knowledge(), self.settings
        )

    def briefings(self) -> BriefingService:
        return BriefingService(
            self.backend, self.llm, self.content, self.settings, load_prompt("daily_briefing")
        )

    def rationales(self) -> SignalRationaleService:
        return SignalRationaleService(
            self.backend, self.llm, self.content, self.settings, load_prompt("signal_rationale")
        )

    async def aclose(self) -> None:
        for close in reversed(self.closers):
            await close()


def build_container(settings: Settings) -> Container:
    if settings.embedding_dimensions != EMBEDDING_DIMENSIONS:
        raise RuntimeError(
            f"EMBEDDING_DIMENSIONS={settings.embedding_dimensions} does not match the "
            f"database vector column ({EMBEDDING_DIMENSIONS}); add a migration first."
        )

    http: httpx.AsyncClient = create_http_client(settings)
    redis = Redis.from_url(settings.redis_url)
    engine = create_engine(settings)
    sessions = create_sessionmaker(engine)

    llm: LLMProvider
    embeddings: EmbeddingProvider
    if settings.llm_provider == "fake":
        llm = FakeLLMProvider()
        embeddings = FakeEmbeddingProvider(settings.embedding_dimensions)
    else:
        llm = OpenAIProvider.from_settings(settings)
        embeddings = OpenAIEmbeddingProvider.from_settings(settings)

    async def redis_ok() -> bool:
        return bool(await redis.ping())

    async def db_ok() -> bool:
        return await ping_database(sessions)

    async def close_redis() -> None:
        await redis.aclose()

    return Container(
        settings=settings,
        backend=HttpBackendDataClient(http, settings, RedisCache(redis)),
        llm=llm,
        embeddings=embeddings,
        conversations=SqlConversationRepository(sessions),
        content=SqlContentRepository(sessions),
        knowledge_repo=SqlKnowledgeRepository(sessions),
        rate_limiter=RedisRateLimiter(redis),
        health_checks={"database": db_ok, "redis": redis_ok},
        closers=[http.aclose, close_redis, engine.dispose],
    )

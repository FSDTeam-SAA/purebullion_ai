import datetime as dt
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr

from pb_ai.assistant.tools.base import ToolContext
from pb_ai.config import Settings
from pb_ai.container import Container
from pb_ai.core.clock import ET
from pb_ai.core.rate_limit import InMemoryRateLimiter
from pb_ai.db.repositories import (
    InMemoryContentRepository,
    InMemoryConversationRepository,
    InMemoryKnowledgeRepository,
)
from pb_ai.main import create_app
from pb_ai.providers.fakes import FakeBackendDataClient, FakeEmbeddingProvider, FakeLLMProvider
from pb_ai.rag.service import KnowledgeService

FIXTURES = Path(__file__).parent / "fixtures" / "backend"
SERVICE_TOKEN = "test-service-token"
# Tue Oct 27 2026, 9:45 AM ET
NOW = dt.datetime(2026, 10, 27, 13, 45, tzinfo=dt.UTC)


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        app_env="test",
        service_token=SecretStr(SERVICE_TOKEN),
        backend_api_token=SecretStr("backend-token"),
        backend_api_base_url="http://backend.test/api/v1/internal/ai",
        llm_provider="fake",
        tier_limits_json={"basic": 3, "pro": 100},
        backend_api_max_retries=2,
    )


@pytest.fixture
def backend() -> FakeBackendDataClient:
    return FakeBackendDataClient.from_fixtures(FIXTURES)


@pytest.fixture
def llm() -> FakeLLMProvider:
    return FakeLLMProvider()


@pytest.fixture
def embeddings() -> FakeEmbeddingProvider:
    return FakeEmbeddingProvider(1536)


@pytest.fixture
def knowledge_repo() -> InMemoryKnowledgeRepository:
    return InMemoryKnowledgeRepository()


@pytest.fixture
def knowledge(
    knowledge_repo: InMemoryKnowledgeRepository,
    embeddings: FakeEmbeddingProvider,
    settings: Settings,
) -> KnowledgeService:
    return KnowledgeService(knowledge_repo, embeddings, settings)


@pytest.fixture
def ctx(backend: FakeBackendDataClient, knowledge: KnowledgeService) -> ToolContext:
    return ToolContext(backend=backend, knowledge=knowledge, now=NOW, tz=ET)


@pytest.fixture
def container(
    settings: Settings,
    backend: FakeBackendDataClient,
    llm: FakeLLMProvider,
    embeddings: FakeEmbeddingProvider,
    knowledge_repo: InMemoryKnowledgeRepository,
) -> Container:
    async def ok() -> bool:
        return True

    return Container(
        settings=settings,
        backend=backend,
        llm=llm,
        embeddings=embeddings,
        conversations=InMemoryConversationRepository(),
        content=InMemoryContentRepository(),
        knowledge_repo=knowledge_repo,
        rate_limiter=InMemoryRateLimiter(),
        health_checks={"database": ok, "redis": ok},
    )


@pytest.fixture
async def client(container: Container) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(container)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


def auth_headers(user_id: str = "user-1", tier: str = "pro") -> dict[str, str]:
    return {
        "Authorization": f"Bearer {SERVICE_TOKEN}",
        "X-User-Id": user_id,
        "X-User-Tier": tier,
    }

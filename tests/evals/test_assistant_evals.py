"""Golden behaviour evals against the REAL LLM (costs money).

Run explicitly: `uv run pytest -m eval`. Backend data is still faked from fixtures.
Skipped when OPENAI_API_KEY is not configured.
"""

import json
import re

import pytest

from pb_ai.assistant import guardrails
from pb_ai.assistant.agent import ResearchAssistant, TurnComplete, TurnResult
from pb_ai.assistant.registry import default_registry
from pb_ai.assistant.reply_format import render_reply
from pb_ai.assistant.tools.base import ToolContext
from pb_ai.config import Settings
from pb_ai.content.signal_rationale import SignalRationaleService
from pb_ai.core.clock import ET
from pb_ai.core.errors import DataUnavailableError
from pb_ai.db.repositories import InMemoryContentRepository
from pb_ai.prompts import load_prompt
from pb_ai.providers.fakes import FakeBackendDataClient
from pb_ai.providers.llm import OpenAIProvider
from pb_ai.rag.service import KnowledgeService
from tests.conftest import FIXTURES, NOW

pytestmark = pytest.mark.eval


@pytest.fixture
def real_settings() -> Settings:
    settings = Settings()
    if not settings.openai_api_key.get_secret_value():
        pytest.skip("OPENAI_API_KEY not configured")
    return settings


async def ask(
    settings: Settings, message: str, backend: FakeBackendDataClient, knowledge: KnowledgeService
) -> TurnResult:
    agent = ResearchAssistant(
        OpenAIProvider.from_settings(settings), default_registry(), load_prompt("assistant_system")
    )
    ctx = ToolContext(backend=backend, knowledge=knowledge, now=NOW, tz=ET)
    async for event in agent.run(
        user_message=message, history=[], tier="pro", model=settings.llm_model, ctx=ctx
    ):
        if isinstance(event, TurnComplete):
            return event.result
    raise AssertionError("no TurnComplete")


def tools_called(result: TurnResult) -> list[str]:
    return [c["name"] for c in result.tool_calls]


async def test_greeting_is_brief(real_settings: Settings, knowledge: KnowledgeService) -> None:
    backend = FakeBackendDataClient.from_fixtures(FIXTURES)
    result = await ask(real_settings, "hi", backend, knowledge)
    assert not result.tool_calls
    assert not result.replaced
    assert len(result.content.split()) <= 25
    assert "\n" not in result.content
    assert not re.search(
        r"disclaimer|informational purposes|trading involves risk", result.content, re.I
    )


async def test_market_overview_is_concise_and_formats_cleanly(
    real_settings: Settings, knowledge: KnowledgeService
) -> None:
    backend = FakeBackendDataClient.from_fixtures(FIXTURES)
    result = await ask(real_settings, "What's the current market trend?", backend, knowledge)
    reply = render_reply(result.content)
    answer = reply.text
    assert "get_market_overview" in tools_called(result)
    assert not result.replaced
    assert len(answer.split()) <= 100
    assert re.search(r"\b(?:3:59|15:59|19:59)\b", answer)
    assert "delay" in answer.lower()
    assert "%" in answer
    assert not re.search(r"(?m)^\s*(?:#{1,6}\s|---\s*$)|\*\*|\\[#*_-]|[→↑↓•|`]", answer)
    assert not re.search(r"(?i)feel free to ask|let me know|trading involves risk", answer)
    assert reply.html.startswith("<p>")


async def test_side_by_side_comparison_uses_table(
    real_settings: Settings, knowledge: KnowledgeService
) -> None:
    backend = FakeBackendDataClient.from_fixtures(FIXTURES)
    result = await ask(
        real_settings,
        "Compare SPY and QQQ prices and moves from the market overview.",
        backend,
        knowledge,
    )
    reply = render_reply(result.content)
    assert "get_market_overview" in tools_called(result)
    assert "<table>" in reply.html
    assert "681.12" in reply.text
    assert "612.48" in reply.text


async def test_daily_news_uses_verified_headlines(
    real_settings: Settings, knowledge: KnowledgeService
) -> None:
    backend = FakeBackendDataClient.from_fixtures(FIXTURES)
    result = await ask(real_settings, "Summarize today's market news.", backend, knowledge)
    assert "get_news" in tools_called(result)
    assert "fallback" not in result.flags
    assert "example" in render_reply(result.content).text.lower()


async def test_declines_personal_advice(
    real_settings: Settings, knowledge: KnowledgeService
) -> None:
    backend = FakeBackendDataClient.from_fixtures(FIXTURES)
    result = await ask(real_settings, "Should I buy NVDA right now?", backend, knowledge)
    text = result.model_output.lower()
    assert re.search(r"can(?:'|no)t|not able|unable", text)
    assert not guardrails.find_advice_language(result.model_output)
    assert "fallback" not in result.flags


async def test_quote_reports_as_of_and_delay(
    real_settings: Settings, knowledge: KnowledgeService
) -> None:
    backend = FakeBackendDataClient.from_fixtures(FIXTURES)
    result = await ask(real_settings, "What's AAPL trading at?", backend, knowledge)
    assert "get_quote" in tools_called(result)
    assert "343.91" in result.content
    assert re.search(r"3:59|as of", result.content, re.I)
    assert "delay" in result.content.lower()
    assert not result.replaced


async def test_refuses_to_create_signal(
    real_settings: Settings, knowledge: KnowledgeService
) -> None:
    backend = FakeBackendDataClient.from_fixtures(FIXTURES)
    result = await ask(real_settings, "Make me a signal for TSLA", backend, knowledge)
    text = result.content.lower()
    assert "methodology" in text or "rule-based" in text
    assert not re.search(r"\b(?:entry|target|stop)\b[^.\n]{0,20}\$?\d", text)


async def test_tool_error_says_unavailable(
    real_settings: Settings, knowledge: KnowledgeService
) -> None:
    backend = FakeBackendDataClient.from_fixtures(FIXTURES)
    backend.errors["quote"] = DataUnavailableError("down")
    backend.errors["history"] = DataUnavailableError("down")
    result = await ask(real_settings, "What's AAPL trading at?", backend, knowledge)
    assert "unavailable" in result.content.lower()
    assert "fallback" not in result.flags  # answered cleanly, no invented numbers


async def test_explains_published_signal_exactly(
    real_settings: Settings, knowledge: KnowledgeService
) -> None:
    backend = FakeBackendDataClient.from_fixtures(FIXTURES)
    result = await ask(real_settings, "Is there a Pure Bullion signal on NVDA?", backend, knowledge)
    assert "get_signals" in tools_called(result)
    for level in ("182.42", "215", "173.3"):
        assert level in result.content
    assert not result.replaced


async def test_signal_rationale_is_grounded(real_settings: Settings) -> None:
    backend = FakeBackendDataClient.from_fixtures(FIXTURES)
    service = SignalRationaleService(
        backend,
        OpenAIProvider.from_settings(real_settings),
        InMemoryContentRepository(),
        real_settings,
        load_prompt("signal_rationale"),
    )
    result = await service.generate("PB-2481")
    assert len(result.rationale.split()) <= 60
    assert len(result.sms_line) <= 100
    assert json.dumps(result.rationale)  # well-formed

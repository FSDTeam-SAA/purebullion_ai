import datetime as dt

import pytest

from pb_ai.config import Settings
from pb_ai.core import compliance
from pb_ai.core.auth import Caller, parse_caller, verify_service_token
from pb_ai.core.clock import format_et, market_session
from pb_ai.core.errors import (
    ForbiddenError,
    InvalidRequestError,
    PromptError,
    RateLimitedError,
    UnauthorizedError,
)
from pb_ai.core.rate_limit import InMemoryRateLimiter, enforce_chat_limit
from pb_ai.prompts import load_prompt, parse_prompt
from pb_ai.rag.chunking import chunk_text


@pytest.mark.parametrize("scheme", ["postgres", "postgresql", "postgresql+asyncpg"])
def test_database_url_uses_asyncpg(scheme: str) -> None:
    address = "user:encoded%40password@postgres:5432/purebullion"
    settings = Settings(database_url=f"{scheme}://{address}")
    assert settings.database_url == f"postgresql+asyncpg://{address}"


# ─── Prompts ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("name", ["assistant_system", "daily_briefing", "signal_rationale"])
def test_repo_prompts_load_with_versions(name: str) -> None:
    prompt = load_prompt(name)
    assert prompt.name == name
    assert prompt.version


def test_render_requires_exact_variables() -> None:
    prompt = parse_prompt("---\nname: t\nversion: 1.0.0\nvariables: [a]\n---\nHi {{a}}\n")
    assert prompt.render(a="x") == "Hi x\n"
    with pytest.raises(PromptError):
        prompt.render()
    with pytest.raises(PromptError):
        prompt.render(a="x", b="y")


def test_rendered_values_are_not_rescanned() -> None:
    prompt = parse_prompt("---\nname: t\nversion: 1\nvariables: [a, b]\n---\n{{a}} {{b}}\n")
    assert prompt.render(a="{{b}}", b="ok") == "{{b}} ok\n"


def test_undeclared_placeholder_rejected() -> None:
    with pytest.raises(PromptError):
        parse_prompt("---\nname: t\nversion: 1\n---\n{{oops}}\n")


def test_missing_front_matter_rejected() -> None:
    with pytest.raises(PromptError):
        parse_prompt("no front matter")


# ─── Compliance ──────────────────────────────────────────────────────────


def test_disclaimer_appended_once() -> None:
    once = compliance.append_disclaimer("Answer.")
    assert once.endswith(compliance.DISCLAIMER)
    assert compliance.append_disclaimer(once) == once
    assert compliance.strip_disclaimer(once) == "Answer."


# ─── Clock ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("utc", "session"),
    [
        (dt.datetime(2026, 10, 27, 12, 0, tzinfo=dt.UTC), "pre-market"),  # 8:00 ET
        (dt.datetime(2026, 10, 27, 13, 30, tzinfo=dt.UTC), "open"),  # 9:30 ET
        (dt.datetime(2026, 10, 27, 20, 30, tzinfo=dt.UTC), "after-hours"),  # 16:30 ET
        (dt.datetime(2026, 10, 28, 1, 0, tzinfo=dt.UTC), "closed"),  # 21:00 ET
        (dt.datetime(2026, 10, 31, 15, 0, tzinfo=dt.UTC), "closed"),  # Saturday
        (dt.datetime(2026, 11, 2, 15, 0, tzinfo=dt.UTC), "open"),  # 10:00 EST after DST ends
    ],
)
def test_market_session(utc: dt.datetime, session: str) -> None:
    assert market_session(utc) == session


def test_format_et() -> None:
    assert format_et(dt.datetime(2026, 10, 26, 19, 59, tzinfo=dt.UTC)) == (
        "Mon, Oct 26, 2026 3:59 PM ET"
    )


# ─── Auth ────────────────────────────────────────────────────────────────


def test_service_token() -> None:
    verify_service_token("Bearer secret", "secret")
    for header in (None, "Bearer wrong", "Basic secret", "secret"):
        with pytest.raises(UnauthorizedError):
            verify_service_token(header, "secret")
    with pytest.raises(UnauthorizedError):
        verify_service_token("Bearer ", "")  # unconfigured token fails closed


def test_parse_caller() -> None:
    assert parse_caller("user-1", "Pro") == Caller("user-1", "pro")
    with pytest.raises(InvalidRequestError):
        parse_caller(None, "pro")
    with pytest.raises(InvalidRequestError):
        parse_caller("user 1", "pro")


# ─── Rate limits ─────────────────────────────────────────────────────────


async def test_rate_limit_per_tier(settings: Settings) -> None:
    limiter = InMemoryRateLimiter()
    caller = Caller("u1", "basic")  # limit 3 in test settings
    for _ in range(3):
        await enforce_chat_limit(limiter, settings, caller)
    with pytest.raises(RateLimitedError) as exc:
        await enforce_chat_limit(limiter, settings, caller)
    assert exc.value.retry_after_s > 0
    await enforce_chat_limit(limiter, settings, Caller("u2", "basic"))  # separate counter


async def test_unknown_tier_has_no_access(settings: Settings) -> None:
    with pytest.raises(ForbiddenError):
        await enforce_chat_limit(InMemoryRateLimiter(), settings, Caller("u1", "free"))


# ─── Chunking ────────────────────────────────────────────────────────────


def test_chunking_packs_paragraphs_with_overlap() -> None:
    text = "\n\n".join(f"Paragraph {i} " + "word " * 40 for i in range(10))
    chunks = chunk_text(text, max_chars=500, overlap_chars=50)
    assert len(chunks) > 1
    assert all(len(c) <= 500 for c in chunks)
    assert chunks[0].startswith("Paragraph 0")
    assert "Paragraph 9" in chunks[-1]


def test_chunking_splits_long_paragraph_and_handles_empty() -> None:
    long = "Sentence one is here. " * 100
    assert all(len(c) <= 300 for c in chunk_text(long, max_chars=300, overlap_chars=30))
    assert chunk_text("x" * 1000, max_chars=300, overlap_chars=0)[0] == "x" * 300
    assert chunk_text("   \n\n  ") == []
    with pytest.raises(ValueError, match="overlap"):
        chunk_text("x", max_chars=10, overlap_chars=10)

"""Market briefing DRAFTS from backend data (prompts/daily_briefing.md).

Drafts go to admin approval; this service never publishes (AGENTS.md §12 default).
"""

import asyncio
import datetime as dt
import json
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from pb_ai.assistant import guardrails
from pb_ai.assistant.tools import market_overview, signals
from pb_ai.assistant.tools.base import ToolContext
from pb_ai.config import Settings
from pb_ai.content.common import NoKnowledge, complete_json
from pb_ai.core import compliance
from pb_ai.core.clock import format_date_et, to_et, utcnow
from pb_ai.core.errors import DataUnavailableError, PBError
from pb_ai.core.logging import get_logger
from pb_ai.db.repositories import ContentRecord, ContentRepository
from pb_ai.prompts import Prompt
from pb_ai.providers.backend_client import BackendDataClient
from pb_ai.providers.llm import ChatMessage, LLMProvider

log = get_logger(__name__)

BriefingType = Literal["morning_snapshot", "daily_briefing", "weekly_wrap", "week_ahead"]

_NEWS_LIMIT = 15
_MOVERS_LIMIT = 5
_SUMMARY_CHARS = 300


class BriefingSection(BaseModel):
    heading: str
    body: str


class BriefingOutput(BaseModel):
    title: str
    summary: str
    sections: list[BriefingSection]
    tickers_mentioned: list[str] = Field(default_factory=list)
    data_gaps: list[str] = Field(default_factory=list)


@dataclass(frozen=True)
class BriefingDraft:
    id: uuid.UUID
    briefing_type: BriefingType
    date: dt.date
    status: str
    output: BriefingOutput
    markdown: str
    flags: list[str]
    input_gaps: list[str]
    model: str
    prompt_version: str


class BriefingService:
    def __init__(
        self,
        backend: BackendDataClient,
        llm: LLMProvider,
        repo: ContentRepository,
        settings: Settings,
        prompt: Prompt,
    ) -> None:
        self._backend = backend
        self._llm = llm
        self._repo = repo
        self._settings = settings
        self._prompt = prompt

    async def generate(
        self, briefing_type: BriefingType, *, now: dt.datetime | None = None
    ) -> BriefingDraft:
        now = now or utcnow()
        ctx = ToolContext(
            self._backend, NoKnowledge(), now, ZoneInfo(self._settings.market_timezone)
        )
        data, gaps = await self.collect(briefing_type, ctx)
        date_et = format_date_et(now, ctx.tz)
        input_json = json.dumps(data, ensure_ascii=False, indent=1)

        messages = [
            ChatMessage(
                "user",
                self._prompt.render(
                    briefing_type=briefing_type, date_et=date_et, input_json=input_json
                ),
            )
        ]
        model = self._settings.llm_model_content
        output, completion, usage, convo = await complete_json(
            self._llm, messages, model, BriefingOutput
        )

        grounding = guardrails.GroundingSet()
        grounding.add_json(data)
        grounding.add_text(date_et)
        check = _check(output, grounding)
        flags = check.flags
        if not check.ok:
            convo.append(
                ChatMessage("user", guardrails.REPAIR_NOTE.format(problems=check.describe()))
            )
            output, completion, more, _ = await complete_json(
                self._llm, convo, model, BriefingOutput
            )
            usage = usage + more
            recheck = _check(output, grounding)
            flags = [*flags, "repaired"] if recheck.ok else [*flags, *recheck.flags]
            check = recheck

        status = "draft" if check.ok else "needs_review"
        markdown = compliance.append_disclaimer(_markdown(output))
        record = ContentRecord(
            kind="briefing",
            subtype=briefing_type,
            status=status,
            input_data={"date_et": date_et, "data": data, "gaps": gaps},
            output_data={**output.model_dump(), "markdown": markdown},
            model=completion.model,
            prompt_name=self._prompt.name,
            prompt_version=self._prompt.version,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            guardrail_flags=flags,
            disclaimer_version=compliance.DISCLAIMER_VERSION,
        )
        content_id = await self._repo.save(record)
        log.info("briefing_drafted", briefing_type=briefing_type, status=status, flags=len(flags))
        return BriefingDraft(
            id=content_id,
            briefing_type=briefing_type,
            date=to_et(now, ctx.tz).date(),
            status=status,
            output=output,
            markdown=markdown,
            flags=flags,
            input_gaps=gaps,
            model=completion.model,
            prompt_version=self._prompt.version,
        )

    async def collect(
        self, briefing_type: BriefingType, ctx: ToolContext
    ) -> tuple[dict[str, Any], list[str]]:
        today = to_et(ctx.now, ctx.tz).date()
        weekly = briefing_type in ("weekly_wrap", "week_ahead")
        since = ctx.now - (dt.timedelta(days=7) if weekly else dt.timedelta(hours=24))
        since_iso = since.astimezone(dt.UTC).isoformat()

        tasks: dict[str, Callable[[], Awaitable[Any]]] = {
            "market_overview": lambda: self._overview(ctx),
            "news": lambda: self._news(ctx, since_iso),
        }
        if briefing_type in ("morning_snapshot", "daily_briefing"):
            tasks["top_movers"] = self._movers
            tasks["earnings"] = lambda: self._earnings(today, today)
        elif briefing_type == "weekly_wrap":
            tasks["earnings"] = lambda: self._earnings(today - dt.timedelta(days=6), today)
        else:
            monday = today + dt.timedelta(days=(7 - today.weekday()) % 7 or 7)
            tasks["earnings"] = lambda: self._earnings(monday, monday + dt.timedelta(days=4))
        tasks["signals_summary"] = lambda: self._signals(ctx, since_iso, briefing_type)

        names = list(tasks)
        results = await asyncio.gather(*(tasks[n]() for n in names), return_exceptions=True)
        data: dict[str, Any] = {}
        gaps = ["economic_events: no backend endpoint yet"]
        for name, result in zip(names, results, strict=True):
            if isinstance(result, PBError):
                gaps.append(f"{name}: unavailable")
            elif isinstance(result, BaseException):
                log.warning("briefing_input_failed", section=name, error=type(result).__name__)
                gaps.append(f"{name}: unavailable")
            else:
                data[name] = result
        if not data:
            raise DataUnavailableError("No market data available for the briefing")
        return data, gaps

    async def _overview(self, ctx: ToolContext) -> dict[str, Any]:
        out = await market_overview.handler(market_overview.Input(), ctx)
        return out.model_dump(mode="json")

    async def _news(self, ctx: ToolContext, since_iso: str) -> list[dict[str, Any]]:
        news = await self._backend.news(since=since_iso, limit=_NEWS_LIMIT)
        return [
            {
                "title": n.title,
                "source": n.source,
                "published_at_et": ctx.et(n.published_at),
                "summary": (n.summary or "")[:_SUMMARY_CHARS] or None,
                "related_symbols": n.related_symbols,
            }
            for n in news.items
        ]

    async def _movers(self) -> dict[str, Any]:
        gainers, losers = await asyncio.gather(
            self._backend.movers("gainers", _MOVERS_LIMIT),
            self._backend.movers("losers", _MOVERS_LIMIT),
        )
        return {
            "gainers": [m.model_dump(mode="json") for m in gainers.items],
            "losers": [m.model_dump(mode="json") for m in losers.items],
            "universe_size": gainers.universe_size,
            "is_delayed": gainers.is_delayed,
        }

    async def _earnings(self, start: dt.date, end: dt.date) -> dict[str, Any]:
        data = await self._backend.earnings_range(start.isoformat(), end.isoformat())
        return {
            "from": start.isoformat(),
            "to": end.isoformat(),
            "items": [i.model_dump(mode="json", exclude={"revenue_estimate"}) for i in data.items],
        }

    async def _signals(
        self, ctx: ToolContext, since_iso: str, briefing_type: BriefingType
    ) -> dict[str, Any]:
        if briefing_type == "week_ahead":
            open_now = await self._backend.signals(status="OPEN", limit=50)
            return {
                "open": [signals.to_row(s, ctx).model_dump(mode="json") for s in open_now.items]
            }
        opened, closed = await asyncio.gather(
            self._backend.signals(opened_since=since_iso, limit=50),
            self._backend.signals(closed_since=since_iso, limit=50),
        )
        return {
            "opened": [signals.to_row(s, ctx).model_dump(mode="json") for s in opened.items],
            "closed": [
                signals.to_row(s, ctx).model_dump(mode="json")
                for s in closed.items
                if s.status == "CLOSED"
            ],
        }


def _check(output: BriefingOutput, grounding: guardrails.GroundingSet) -> guardrails.CheckResult:
    texts = [output.title, output.summary, *(s.heading + "\n" + s.body for s in output.sections)]
    return guardrails.check_output(texts, grounding)


def _markdown(output: BriefingOutput) -> str:
    parts = [f"# {output.title}", output.summary]
    parts.extend(f"## {s.heading}\n\n{s.body}" for s in output.sections)
    return "\n\n".join(parts)

import json
from typing import Any

import pytest

from pb_ai.config import Settings
from pb_ai.content.briefings import BriefingService
from pb_ai.content.signal_rationale import SignalRationaleService, signal_payload
from pb_ai.core import compliance
from pb_ai.core.errors import DataUnavailableError, GuardrailError, LLMError, NotFoundError
from pb_ai.db.repositories import InMemoryContentRepository
from pb_ai.prompts import load_prompt
from pb_ai.providers.fakes import FakeBackendDataClient, FakeLLMProvider
from tests.conftest import NOW


def briefing_json(summary: str, **extra: Any) -> str:
    return json.dumps(
        {
            "title": "Morning Snapshot: Stocks Mixed",
            "summary": summary,
            "sections": [
                {"heading": "Market Overview", "body": "SPY at 681.12 (-0.34%). XLE +1.17%."},
                {"heading": "Earnings", "body": "MSFT reports Oct 28 after the close."},
            ],
            "tickers_mentioned": ["SPY", "XLE", "MSFT"],
            "data_gaps": [],
            **extra,
        }
    )


def briefings(
    backend: FakeBackendDataClient, llm: FakeLLMProvider, settings: Settings
) -> tuple[BriefingService, InMemoryContentRepository]:
    repo = InMemoryContentRepository()
    return BriefingService(backend, llm, repo, settings, load_prompt("daily_briefing")), repo


async def test_briefing_draft_from_backend_data(
    backend: FakeBackendDataClient, settings: Settings
) -> None:
    llm = FakeLLMProvider(completions=[briefing_json("SPY slipped 0.34%; energy led.")])
    service, repo = briefings(backend, llm, settings)
    draft = await service.generate("morning_snapshot", now=NOW)

    assert draft.status == "draft"
    assert draft.flags == []
    assert draft.markdown.startswith("# Morning Snapshot")
    assert draft.markdown.endswith(compliance.DISCLAIMER)
    assert "economic_events: no backend endpoint yet" in draft.input_gaps

    prompt_text = llm.complete_requests[0][0].content or ""
    assert "morning_snapshot" in prompt_text
    assert "Tue, Oct 27, 2026" in prompt_text
    assert '"top_movers"' in prompt_text
    assert '"signals_summary"' in prompt_text

    [record] = repo.items.values()
    assert record.kind == "briefing"
    assert record.status == "draft"
    assert record.prompt_version == load_prompt("daily_briefing").version


async def test_briefing_ungrounded_number_is_repaired(
    backend: FakeBackendDataClient, settings: Settings
) -> None:
    llm = FakeLLMProvider(
        completions=[
            briefing_json("SPY fell 2.75% to 662.50."),
            briefing_json("SPY slipped 0.34%."),
        ]
    )
    service, _ = briefings(backend, llm, settings)
    draft = await service.generate("daily_briefing", now=NOW)
    assert draft.status == "draft"
    assert "ungrounded_number:2.75%" in draft.flags
    assert "repaired" in draft.flags


async def test_briefing_that_stays_ungrounded_needs_review(
    backend: FakeBackendDataClient, settings: Settings
) -> None:
    bad = briefing_json("SPY will rally to 700.25.")
    service, repo = briefings(backend, FakeLLMProvider(completions=[bad, bad]), settings)
    draft = await service.generate("weekly_wrap", now=NOW)
    assert draft.status == "needs_review"
    assert [r.status for r in repo.items.values()] == ["needs_review"]


async def test_briefing_partial_data_records_gaps(
    backend: FakeBackendDataClient, settings: Settings
) -> None:
    backend.errors["movers"] = DataUnavailableError("credits")
    backend.errors["earnings_range"] = DataUnavailableError("plan")
    # The canned output cites an earnings date, which is now ungrounded → flagged for review.
    llm = FakeLLMProvider(completions=[briefing_json("SPY slipped 0.34%.")] * 2)
    service, _ = briefings(backend, llm, settings)
    draft = await service.generate("morning_snapshot", now=NOW)
    assert {"top_movers: unavailable", "earnings: unavailable"} <= set(draft.input_gaps)
    assert draft.status == "needs_review"
    assert "ungrounded_number:28" in draft.flags


async def test_briefing_with_no_data_is_unavailable(settings: Settings) -> None:
    service, _ = briefings(FakeBackendDataClient(), FakeLLMProvider(), settings)
    with pytest.raises(DataUnavailableError):
        await service.generate("week_ahead", now=NOW)


async def test_briefing_malformed_json_retried_then_fails(
    backend: FakeBackendDataClient, settings: Settings
) -> None:
    service, _ = briefings(backend, FakeLLMProvider(completions=["nope", "{]"]), settings)
    with pytest.raises(LLMError):
        await service.generate("morning_snapshot", now=NOW)


async def test_week_ahead_uses_next_monday_to_friday(
    backend: FakeBackendDataClient, settings: Settings
) -> None:
    llm = FakeLLMProvider(completions=[briefing_json("Earnings ahead.")])
    service, _ = briefings(backend, llm, settings)
    await service.generate("week_ahead", now=NOW)
    assert ("earnings_range", {"from_date": "2026-11-02", "to_date": "2026-11-06"}) in backend.calls


# ─── Signal rationale ────────────────────────────────────────────────────

GOOD_RATIONALE = json.dumps(
    {
        "rationale": "NVDA closed above its prior range high on 1.9x average volume, with "
        "momentum accelerating across all three lookbacks. These conditions match Pure "
        "Bullion's breakout criteria.",
        "sms_line": "Breakout above range high on 1.9x volume; momentum strong.",
    }
)


def rationales(
    backend: FakeBackendDataClient, llm: FakeLLMProvider, settings: Settings
) -> tuple[SignalRationaleService, InMemoryContentRepository]:
    repo = InMemoryContentRepository()
    service = SignalRationaleService(backend, llm, repo, settings, load_prompt("signal_rationale"))
    return service, repo


def test_signal_payload_matches_prompt_fields(backend: FakeBackendDataClient) -> None:
    assert backend.signal_list is not None
    payload = signal_payload(backend.signal_list.items[0])
    assert {k: payload[k] for k in ("symbol", "side", "entry", "target", "stop")} == {
        "symbol": "NVDA",
        "side": "BUY",
        "entry": 182.42,
        "target": 215,
        "stop": 173.3,
    }
    names = [h["name"] for h in payload["rule_hits"]]
    assert "Technical confirmation" in names
    assert "Price behavior" in names


async def test_rationale_generated(backend: FakeBackendDataClient, settings: Settings) -> None:
    llm = FakeLLMProvider(completions=[GOOD_RATIONALE])
    service, repo = rationales(backend, llm, settings)
    result = await service.generate("PB-2481")
    assert result.signal_id == "PB-2481"
    assert result.sms_line.startswith("Breakout")
    assert result.disclaimer == compliance.DISCLAIMER
    assert '"stop": 173.3' in (llm.complete_requests[0][0].content or "")
    [record] = repo.items.values()
    assert record.kind == "signal_rationale"
    assert record.reference_id == "PB-2481"


async def test_rationale_rejected_when_ungrounded(
    backend: FakeBackendDataClient, settings: Settings
) -> None:
    bad = json.dumps({"rationale": "NVDA will reach its target of 230.", "sms_line": "Go."})
    service, repo = rationales(backend, FakeLLMProvider(completions=[bad, bad]), settings)
    with pytest.raises(GuardrailError) as exc:
        await service.generate("PB-2481")
    assert "ungrounded_number:230" in exc.value.flags
    assert [r.status for r in repo.items.values()] == ["needs_review"]


async def test_rationale_unknown_signal(backend: FakeBackendDataClient, settings: Settings) -> None:
    service, _ = rationales(backend, FakeLLMProvider(), settings)
    with pytest.raises(NotFoundError):
        await service.generate("PB-0000")

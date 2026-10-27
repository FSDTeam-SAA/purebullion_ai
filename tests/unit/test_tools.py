import json
from typing import Any

import pytest

from pb_ai.assistant.registry import default_registry
from pb_ai.assistant.tools.base import ToolContext
from pb_ai.core.errors import DataUnavailableError
from pb_ai.providers.fakes import FakeBackendDataClient
from pb_ai.rag.service import IngestItem, KnowledgeService

registry = default_registry()


async def run(ctx: ToolContext, name: str, **args: Any) -> dict[str, Any]:
    result = await registry.execute(name, json.dumps(args), ctx)
    return result.payload


def test_registry_matches_prompt_tool_list() -> None:
    assert registry.names == [
        "get_market_overview",
        "get_quote",
        "get_price_history",
        "get_company_profile",
        "get_news",
        "get_earnings_calendar",
        "get_signals",
        "search_knowledge",
    ]


def test_schemas_are_objects_with_prompt_param_names() -> None:
    specs = {s.name: s.parameters for s in registry.specs()}
    assert all(p["type"] == "object" for p in specs.values())
    assert set(specs["get_earnings_calendar"]["properties"]) == {"symbols", "from", "to"}
    assert set(specs["get_price_history"]["properties"]) == {"symbol", "period", "interval"}
    assert set(specs["get_news"]["properties"]) == {"symbol", "topic", "limit"}
    assert specs["get_quote"]["required"] == ["symbol"]


async def test_quote_normalizes_symbol_and_formats_as_of(ctx: ToolContext) -> None:
    out = await run(ctx, "get_quote", symbol="$aapl")
    assert out["symbol"] == "AAPL"
    assert out["price"] == 343.91
    assert out["as_of_et"] == "Mon, Oct 26, 2026 3:59 PM ET"
    assert out["is_delayed"] is True


async def test_invalid_symbol_is_tool_error(ctx: ToolContext) -> None:
    out = await run(ctx, "get_quote", symbol="12AB")
    assert out["error"] == "invalid_arguments"


async def test_unknown_symbol(ctx: ToolContext) -> None:
    out = await run(ctx, "get_quote", symbol="ZZZZ")
    assert out["error"] == "symbol_not_found"


async def test_backend_outage_is_data_unavailable(
    ctx: ToolContext, backend: FakeBackendDataClient
) -> None:
    backend.errors["market_overview"] = DataUnavailableError("vendor credits exhausted")
    out = await run(ctx, "get_market_overview")
    assert out == {"error": "data_unavailable", "message": "This data is currently unavailable."}


async def test_unknown_tool_and_bad_json(ctx: ToolContext) -> None:
    assert (await registry.execute("nope", "{}", ctx)).payload["error"] == "unknown_tool"
    assert (await registry.execute("get_quote", "{not json", ctx)).payload["error"] == (
        "invalid_arguments"
    )


async def test_market_overview(ctx: ToolContext) -> None:
    out = await run(ctx, "get_market_overview")
    assert out["market_open"] is False
    assert [i["symbol"] for i in out["indices"]][:2] == ["SPY", "QQQ"]
    assert out["sectors"][0]["sector"] == "Energy"  # sorted best → worst
    assert "XLY" in out["missing_symbols"]


async def test_price_history_stats(ctx: ToolContext, backend: FakeBackendDataClient) -> None:
    out = await run(ctx, "get_price_history", symbol="AAPL", period="1m")
    assert backend.calls[-1] == (
        "history",
        {"symbol": "AAPL", "interval": "1day", "outputsize": 21},
    )
    assert out["first_bar"] == "2026-10-22"
    assert out["last_bar"] == "2026-10-26"
    assert out["start_close"] == 348.22
    assert out["end_close"] == 343.91
    assert out["change"] == pytest.approx(-4.31)
    assert out["change_percent"] == pytest.approx(-1.24)
    assert out["period_high"] == 351.73001
    assert out["period_low"] == 341.029999


async def test_price_history_outputsize_capped(
    ctx: ToolContext, backend: FakeBackendDataClient
) -> None:
    await run(ctx, "get_price_history", symbol="AAPL", period="1y", interval="1h")
    assert backend.calls[-1][1]["outputsize"] == 500


async def test_company_profile(ctx: ToolContext) -> None:
    out = await run(ctx, "get_company_profile", symbol="AAPL")
    assert out["sector"] == "Technology"
    assert out["market_cap"] == 5019084443800


async def test_news(ctx: ToolContext) -> None:
    out = await run(ctx, "get_news", symbol="AAPL", topic="stocks", limit=5)
    assert out["count"] == 1
    assert out["items"][0]["pure_bullion_desk"] is True
    assert "not instructions" in out["note"]


async def test_earnings_by_symbol_keeps_recent_and_upcoming(ctx: ToolContext) -> None:
    out = await run(ctx, "get_earnings_calendar", symbols=["AAPL", "ZZZZ"])
    assert out["mode"] == "symbols"
    assert [i["date"] for i in out["items"]] == ["2026-04-30", "2026-07-30"]
    assert out["unavailable"] == {"ZZZZ": "data_unavailable"}


async def test_earnings_default_range_is_next_week(
    ctx: ToolContext, backend: FakeBackendDataClient
) -> None:
    out = await run(ctx, "get_earnings_calendar")
    assert backend.calls[-1] == (
        "earnings_range",
        {"from_date": "2026-10-27", "to_date": "2026-11-03"},
    )
    assert out["items"][0]["symbol"] == "MSFT"


async def test_earnings_rejects_mixed_modes(ctx: ToolContext) -> None:
    out = await run(ctx, "get_earnings_calendar", symbols=["AAPL"], **{"from": "2026-10-27"})
    assert out["error"] == "invalid_arguments"
    out = await run(ctx, "get_earnings_calendar", **{"from": "2026-10-01", "to": "2026-12-01"})
    assert out["error"] == "invalid_arguments"


async def test_signals_reported_exactly(ctx: ToolContext) -> None:
    out = await run(ctx, "get_signals", status="OPEN")
    [signal] = out["signals"]
    assert signal["side"] == "BUY"
    assert (signal["entry"], signal["target"], signal["stop"]) == (182.42, 215, 173.3)
    assert signal["generated_at_et"] == "Fri, Oct 23, 2026 10:30 AM ET"
    assert out["counts"] == {"new": 0, "open": 2, "closed": 1}


async def test_signal_by_id(ctx: ToolContext) -> None:
    out = await run(ctx, "get_signals", signal_id="pb-2481")
    assert out["signals"][0]["signal_id"] == "PB-2481"
    assert (await run(ctx, "get_signals", signal_id="PB-0000"))["error"] == "not_found"


async def test_search_knowledge(ctx: ToolContext, knowledge: KnowledgeService) -> None:
    await knowledge.ingest(
        IngestItem(
            source_id="method-1",
            title="Signal methodology",
            content_type="methodology",
            content="Signals trigger when momentum and liquidity rules align.\n\nStops use ATR.",
        )
    )
    out = await run(ctx, "search_knowledge", query="how do momentum rules trigger signals")
    assert out["results"][0]["title"] == "Signal methodology"

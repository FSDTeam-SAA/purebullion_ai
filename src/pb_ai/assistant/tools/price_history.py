"""get_price_history — OHLCV bars plus deterministic summary stats for a period.

Summary stats (period change, high/low, average volume) are computed here so the model can
cite them as tool results instead of doing arithmetic itself.
"""

import math
from typing import Literal

from pydantic import BaseModel, Field

from pb_ai.assistant.tools.base import (
    Symbol,
    Tool,
    ToolContext,
    ToolInput,
    ToolOutput,
    round_or_none,
)
from pb_ai.providers.backend_models import Bar

Period = Literal["1d", "5d", "1m", "3m", "6m", "1y", "2y", "5y"]
Interval = Literal["5min", "15min", "30min", "1h", "1day", "1week", "1month"]

# Trading days per period, and the default bar interval for it.
_PERIODS: dict[str, tuple[int, str]] = {
    "1d": (1, "15min"),
    "5d": (5, "1h"),
    "1m": (21, "1day"),
    "3m": (63, "1day"),
    "6m": (126, "1day"),
    "1y": (252, "1day"),
    "2y": (504, "1week"),
    "5y": (1260, "1week"),
}
_BARS_PER_DAY: dict[str, float] = {
    "5min": 78,
    "15min": 26,
    "30min": 13,
    "1h": 7,
    "1day": 1,
    "1week": 1 / 5,
    "1month": 1 / 21,
}
_MAX_OUTPUTSIZE = 500
_MAX_BARS_RETURNED = 30


class Input(ToolInput):
    symbol: Symbol = Field(description="Ticker symbol")
    period: Period = Field(default="3m", description="Lookback window")
    interval: Interval | None = Field(
        default=None, description="Bar size; defaults to a sensible size for the period"
    )


class BarRow(BaseModel):
    datetime: str
    open: float
    high: float
    low: float
    close: float
    volume: float | None


class Output(ToolOutput):
    symbol: str
    period: str
    interval: str
    currency: str | None
    bar_count: int
    first_bar: str
    last_bar: str
    start_close: float
    end_close: float
    change: float
    change_percent: float | None
    period_high: float
    period_low: float
    average_volume: float | None
    bars: list[BarRow] = Field(description="Chronological, sampled to at most 30 bars")
    bars_sampled: bool
    as_of: str | None
    as_of_et: str | None
    is_delayed: bool
    source: str


def _outputsize(period: str, interval: str) -> int:
    days, _ = _PERIODS[period]
    return max(1, min(_MAX_OUTPUTSIZE, math.ceil(days * _BARS_PER_DAY[interval])))


def _sample(bars: list[Bar], limit: int) -> list[Bar]:
    if len(bars) <= limit:
        return bars
    step = (len(bars) - 1) / (limit - 1)
    return [bars[round(i * step)] for i in range(limit)]


async def handler(inp: Input, ctx: ToolContext) -> Output:
    interval = inp.interval or _PERIODS[inp.period][1]
    data = await ctx.backend.history(inp.symbol, interval, _outputsize(inp.period, interval))
    bars = sorted(data.bars, key=lambda b: b.datetime)  # backend returns newest first
    first, last = bars[0], bars[-1]
    volumes = [b.volume for b in bars if b.volume is not None]
    change = last.close - first.close
    sampled = _sample(bars, _MAX_BARS_RETURNED)
    return Output(
        symbol=data.symbol,
        period=inp.period,
        interval=data.interval,
        currency=data.currency,
        bar_count=len(bars),
        first_bar=first.datetime,
        last_bar=last.datetime,
        start_close=first.close,
        end_close=last.close,
        change=round(change, 4),
        change_percent=round_or_none(change / first.close * 100 if first.close else None, 2),
        period_high=max(b.high for b in bars),
        period_low=min(b.low for b in bars),
        average_volume=round(sum(volumes) / len(volumes)) if volumes else None,
        bars=[BarRow.model_validate(b.model_dump()) for b in sampled],
        bars_sampled=len(sampled) < len(bars),
        as_of=data.as_of.isoformat() if data.as_of else None,
        as_of_et=ctx.et(data.as_of),
        is_delayed=data.is_delayed,
        source=data.source,
    )


TOOL = Tool(
    name="get_price_history",
    description=(
        "Price history for one symbol over a period, with precomputed change, change_percent, "
        "period high/low and average volume. Use these stats instead of calculating your own."
    ),
    input_model=Input,
    handler=handler,
)

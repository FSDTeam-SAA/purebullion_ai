"""Pydantic models for the backend's internal AI data API (`/api/v1/internal/ai`).

Keep in sync with the backend's `src/modules/ai-data` module. Fields use the backend's
camelCase names on the wire and snake_case in Python. Unknown fields are ignored.
"""

import datetime as dt
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel


class BackendModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore")


# ─── Quotes ──────────────────────────────────────────────────────────────


class Quote(BackendModel):
    symbol: str
    name: str | None = None
    exchange: str | None = None
    price: float
    open: float | None = None
    high: float | None = None
    low: float | None = None
    previous_close: float | None = None
    change: float | None = None
    percent_change: float | None = None
    volume: float | None = None
    avg_volume: float | None = None
    fifty_two_week_high: float | None = None
    fifty_two_week_low: float | None = None
    is_market_open: bool | None = None
    as_of: dt.datetime
    # Present on the single-quote endpoint; batch carries them at the top level.
    source: str | None = None
    is_delayed: bool | None = None


class QuoteBatch(BackendModel):
    items: list[Quote]
    missing: list[str] = Field(default_factory=list)
    source: str
    is_delayed: bool
    as_of: dt.datetime | None = None


# ─── Market overview ─────────────────────────────────────────────────────


class IndexLevel(BackendModel):
    symbol: str
    label: str
    price: float
    change: float | None = None
    percent_change: float | None = None
    volume: float | None = None
    as_of: dt.datetime


class SectorPerformance(BackendModel):
    symbol: str
    sector_name: str
    price: float
    change: float | None = None
    percent_change: float | None = None
    as_of: dt.datetime


class MarketStatus(BackendModel):
    is_open: bool
    exchange: str
    time_to_open: str | None = None
    time_to_close: str | None = None


class MarketOverview(BackendModel):
    indices: list[IndexLevel]
    sectors: list[SectorPerformance]
    market_status: MarketStatus
    missing: list[str] = Field(default_factory=list)
    source: str
    is_delayed: bool
    as_of: dt.datetime | None = None


# ─── History ─────────────────────────────────────────────────────────────


class Bar(BackendModel):
    # "YYYY-MM-DD" for daily+ intervals, "YYYY-MM-DD HH:mm:ss" (UTC) intraday
    datetime: str
    open: float
    high: float
    low: float
    close: float
    volume: float | None = None


class PriceHistory(BackendModel):
    symbol: str
    interval: str
    currency: str | None = None
    exchange_timezone: str | None = None
    bars: list[Bar]  # newest first
    source: str
    is_delayed: bool
    as_of: dt.datetime | None = None


# ─── Profile ─────────────────────────────────────────────────────────────


class CompanyProfile(BackendModel):
    symbol: str
    name: str | None = None
    sector: str | None = None
    industry: str | None = None
    description: str | None = None
    exchange: str | None = None
    country: str | None = None
    website: str | None = None
    market_cap: float | None = None
    retrieved_at: dt.datetime
    source: str


# ─── Movers ──────────────────────────────────────────────────────────────

MoverDirection = Literal["gainers", "losers", "active"]


class Mover(BackendModel):
    symbol: str
    name: str | None = None
    price: float
    change: float | None = None
    percent_change: float | None = None
    volume: float | None = None
    as_of: dt.datetime


class Movers(BackendModel):
    direction: MoverDirection
    universe_size: int
    items: list[Mover]
    missing: list[str] = Field(default_factory=list)
    source: str
    is_delayed: bool
    as_of: dt.datetime | None = None


# ─── Earnings ────────────────────────────────────────────────────────────


class EarningsItem(BackendModel):
    symbol: str | None = None
    company_name: str | None = None
    date: dt.date | None = None
    time: Literal["BMO", "AMC", "UNKNOWN"] = "UNKNOWN"
    eps_estimate: float | None = None
    eps_actual: float | None = None
    revenue_estimate: float | None = None


class Earnings(BackendModel):
    mode: Literal["symbol", "range"]
    symbol: str | None = None
    from_date: str | None = Field(default=None, alias="from")
    to_date: str | None = Field(default=None, alias="to")
    items: list[EarningsItem]
    source: str
    retrieved_at: dt.datetime


# ─── News ────────────────────────────────────────────────────────────────

NewsCategory = Literal["technology", "stocks", "etfs", "economy", "education"]


class NewsItem(BackendModel):
    id: str
    title: str | None = None
    source: str | None = None
    url: str | None = None
    published_at: dt.datetime | None = None
    summary: str | None = None
    category: str | None = None
    related_symbols: list[str] = Field(default_factory=list)
    is_desk_publication: bool = False


class NewsList(BackendModel):
    items: list[NewsItem]
    count: int


# ─── Signals ─────────────────────────────────────────────────────────────

SignalStatus = Literal["NEW", "OPEN", "CLOSED"]


class RuleHits(BackendModel):
    condition_details: dict[str, str | None] | None = None
    market_condition: str | None = None
    price_behavior: str | None = None
    momentum: str | None = None
    liquidity: str | None = None
    risk: str | None = None
    setup: str | None = None


class Signal(BackendModel):
    signal_id: str | None = None
    symbol: str | None = None
    company_name: str | None = None
    asset_type: str | None = None
    type: str | None = None  # BUY / SELL
    direction: str | None = None  # Long / Short
    status: str | None = None
    entry: float | None = None
    target: float | None = None
    stop_loss: float | None = None
    last_exit: float | None = None
    return_pct: float | None = None
    risk_reward: str | None = None
    typical_hold: str | None = None
    opened_at: dt.datetime | None = None
    closed_at: dt.datetime | None = None
    updated_at: dt.datetime | None = None
    rationale_title: str | None = None
    signal_rationale: str | None = None
    rule_hits: RuleHits = Field(default_factory=RuleHits)


class SignalCounts(BackendModel):
    new: int = 0
    open: int = 0
    closed: int = 0


class SignalList(BackendModel):
    items: list[Signal]
    counts: SignalCounts = Field(default_factory=SignalCounts)

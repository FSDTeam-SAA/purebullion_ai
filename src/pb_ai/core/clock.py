"""Time helpers: Eastern-time formatting and a clock-based U.S. session label."""

import datetime as dt
from typing import Literal
from zoneinfo import ZoneInfo

MarketSession = Literal["open", "pre-market", "after-hours", "closed"]

ET = ZoneInfo("America/New_York")


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def to_et(value: dt.datetime, tz: ZoneInfo = ET) -> dt.datetime:
    if value.tzinfo is None:
        value = value.replace(tzinfo=dt.UTC)
    return value.astimezone(tz)


def format_et(value: dt.datetime, tz: ZoneInfo = ET) -> str:
    """e.g. "Mon, Oct 26, 2026 3:59 PM ET"."""
    local = to_et(value, tz)
    hour = local.hour % 12 or 12
    return f"{local:%a, %b} {local.day}, {local.year} {hour}:{local:%M %p} ET"


def format_date_et(value: dt.datetime, tz: ZoneInfo = ET) -> str:
    """e.g. "Tue, Oct 27, 2026"."""
    local = to_et(value, tz)
    return f"{local:%a, %b} {local.day}, {local.year}"


def market_session(now: dt.datetime, tz: ZoneInfo = ET) -> MarketSession:
    """Session by the regular NYSE clock (weekdays). Exchange holidays are not modelled —
    the authoritative status comes from the backend's market-overview endpoint."""
    local = to_et(now, tz)
    if local.weekday() >= 5:
        return "closed"
    minutes = local.hour * 60 + local.minute
    if 4 * 60 <= minutes < 9 * 60 + 30:
        return "pre-market"
    if 9 * 60 + 30 <= minutes < 16 * 60:
        return "open"
    if 16 * 60 <= minutes < 20 * 60:
        return "after-hours"
    return "closed"

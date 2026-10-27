"""get_earnings_calendar — earnings dates per symbol, or everything reporting in a date range."""

import asyncio
import datetime as dt
from typing import Literal, Self

from pydantic import BaseModel, Field, model_validator

from pb_ai.assistant.tools.base import Symbol, Tool, ToolContext, ToolInput, ToolOutput
from pb_ai.core.clock import to_et
from pb_ai.core.errors import DataUnavailableError, PBError
from pb_ai.providers.backend_models import EarningsItem

_MAX_SYMBOLS = 5
_MAX_RANGE_DAYS = 31  # backend limit
_DEFAULT_RANGE_DAYS = 7
_MAX_RANGE_ITEMS = 100
_PAST_PER_SYMBOL = 2


class Input(ToolInput):
    symbols: list[Symbol] | None = Field(
        default=None, max_length=_MAX_SYMBOLS, description="Up to 5 tickers"
    )
    from_date: dt.date | None = Field(default=None, alias="from", description="YYYY-MM-DD")
    to_date: dt.date | None = Field(default=None, alias="to", description="YYYY-MM-DD")

    @model_validator(mode="after")
    def _one_mode(self) -> Self:
        if self.symbols and (self.from_date or self.to_date):
            raise ValueError("use either symbols or from/to, not both")
        if self.from_date and self.to_date:
            if self.from_date > self.to_date:
                raise ValueError("from must be on or before to")
            if (self.to_date - self.from_date).days > _MAX_RANGE_DAYS:
                raise ValueError(f"date range may span at most {_MAX_RANGE_DAYS} days")
        return self


class EarningsRow(BaseModel):
    symbol: str | None
    company_name: str | None
    date: str | None
    time: Literal["BMO", "AMC", "UNKNOWN"]
    eps_estimate: float | None
    eps_actual: float | None


class Output(ToolOutput):
    mode: Literal["symbols", "range"]
    from_date: str | None = None
    to_date: str | None = None
    items: list[EarningsRow]
    truncated: bool = False
    unavailable: dict[str, str] = Field(default_factory=dict)
    note: str = "time: BMO = before market open, AMC = after market close."


def _row(item: EarningsItem) -> EarningsRow:
    return EarningsRow(
        symbol=item.symbol,
        company_name=item.company_name,
        date=item.date.isoformat() if item.date else None,
        time=item.time,
        eps_estimate=item.eps_estimate,
        eps_actual=item.eps_actual,
    )


async def _for_symbol(
    symbol: str, ctx: ToolContext, today: dt.date
) -> tuple[str, list[EarningsRow] | str]:
    try:
        data = await ctx.backend.earnings_for_symbol(symbol)
    except PBError as exc:
        return symbol, exc.code.lower()
    dated = [i for i in data.items if i.date is not None]
    past = [i for i in dated if i.date is not None and i.date < today][-_PAST_PER_SYMBOL:]
    upcoming = [i for i in dated if i.date is not None and i.date >= today]
    return symbol, [_row(i) for i in past + upcoming]


async def handler(inp: Input, ctx: ToolContext) -> Output:
    today = to_et(ctx.now, ctx.tz).date()

    if inp.symbols:
        results = await asyncio.gather(*(_for_symbol(s, ctx, today) for s in inp.symbols))
        items: list[EarningsRow] = []
        unavailable: dict[str, str] = {}
        for symbol, result in results:
            if isinstance(result, str):
                unavailable[symbol] = result
            else:
                items.extend(result)
        if not items and unavailable:
            raise DataUnavailableError("Earnings data is currently unavailable")
        return Output(mode="symbols", items=items, unavailable=unavailable)

    start = inp.from_date or today
    end = inp.to_date or start + dt.timedelta(days=_DEFAULT_RANGE_DAYS)
    if (end - start).days > _MAX_RANGE_DAYS or end < start:
        end = start + dt.timedelta(days=_DEFAULT_RANGE_DAYS)
    data = await ctx.backend.earnings_range(start.isoformat(), end.isoformat())
    rows = [_row(i) for i in data.items]
    return Output(
        mode="range",
        from_date=start.isoformat(),
        to_date=end.isoformat(),
        items=rows[:_MAX_RANGE_ITEMS],
        truncated=len(rows) > _MAX_RANGE_ITEMS,
    )


TOOL = Tool(
    name="get_earnings_calendar",
    description=(
        "Earnings dates (BMO/AMC) and EPS estimate/actual. Pass `symbols` for specific "
        "companies, or `from`/`to` (max 31 days) for everything reporting in a range. "
        "With no arguments, returns the next 7 days."
    ),
    input_model=Input,
    handler=handler,
)

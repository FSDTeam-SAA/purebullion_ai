"""get_market_overview — index proxies, sector ETFs, market status."""

from pydantic import BaseModel

from pb_ai.assistant.tools.base import Tool, ToolContext, ToolInput, ToolOutput


class Input(ToolInput):
    pass


class IndexRow(BaseModel):
    symbol: str
    label: str
    price: float
    change: float | None
    percent_change: float | None
    as_of_et: str | None


class SectorRow(BaseModel):
    symbol: str
    sector: str
    price: float
    change: float | None
    percent_change: float | None


class Output(ToolOutput):
    market_open: bool
    exchange: str
    time_to_open: str | None
    time_to_close: str | None
    indices: list[IndexRow]
    sectors: list[SectorRow]
    missing_symbols: list[str]
    as_of: str | None
    as_of_et: str | None
    is_delayed: bool
    source: str


async def handler(_: Input, ctx: ToolContext) -> Output:
    data = await ctx.backend.market_overview()
    return Output(
        market_open=data.market_status.is_open,
        exchange=data.market_status.exchange,
        time_to_open=data.market_status.time_to_open,
        time_to_close=data.market_status.time_to_close,
        indices=[
            IndexRow(
                symbol=i.symbol,
                label=i.label,
                price=i.price,
                change=i.change,
                percent_change=i.percent_change,
                as_of_et=ctx.et(i.as_of),
            )
            for i in data.indices
        ],
        sectors=[
            SectorRow(
                symbol=s.symbol,
                sector=s.sector_name,
                price=s.price,
                change=s.change,
                percent_change=s.percent_change,
            )
            for s in sorted(data.sectors, key=lambda s: s.percent_change or 0.0, reverse=True)
        ],
        missing_symbols=data.missing,
        as_of=data.as_of.isoformat() if data.as_of else None,
        as_of_et=ctx.et(data.as_of),
        is_delayed=data.is_delayed,
        source=data.source,
    )


TOOL = Tool(
    name="get_market_overview",
    description=(
        "Current U.S. market overview: index ETF proxies (SPY, QQQ, DIA, IWM, VXX, TLT), "
        "SPDR sector ETF performance, and whether the NYSE is open. Includes as_of and is_delayed."
    ),
    input_model=Input,
    handler=handler,
)

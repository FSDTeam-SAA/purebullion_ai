"""get_quote — latest price for one symbol."""

from pydantic import Field

from pb_ai.assistant.tools.base import Symbol, Tool, ToolContext, ToolInput, ToolOutput


class Input(ToolInput):
    symbol: Symbol = Field(description="Ticker symbol, e.g. MSFT or SPY")


class Output(ToolOutput):
    symbol: str
    name: str | None
    exchange: str | None
    price: float
    change: float | None
    percent_change: float | None
    open: float | None
    high: float | None
    low: float | None
    previous_close: float | None
    volume: float | None
    average_volume: float | None
    fifty_two_week_high: float | None
    fifty_two_week_low: float | None
    market_open: bool | None
    as_of: str
    as_of_et: str | None
    is_delayed: bool | None
    source: str | None


async def handler(inp: Input, ctx: ToolContext) -> Output:
    q = await ctx.backend.quote(inp.symbol)
    return Output(
        symbol=q.symbol,
        name=q.name,
        exchange=q.exchange,
        price=q.price,
        change=q.change,
        percent_change=q.percent_change,
        open=q.open,
        high=q.high,
        low=q.low,
        previous_close=q.previous_close,
        volume=q.volume,
        average_volume=q.avg_volume,
        fifty_two_week_high=q.fifty_two_week_high,
        fifty_two_week_low=q.fifty_two_week_low,
        market_open=q.is_market_open,
        as_of=q.as_of.isoformat(),
        as_of_et=ctx.et(q.as_of),
        is_delayed=q.is_delayed,
        source=q.source,
    )


TOOL = Tool(
    name="get_quote",
    description=(
        "Latest price, change, % change, volume and 52-week range for one stock or ETF. "
        "Always report as_of_et, and say the data is delayed when is_delayed is true."
    ),
    input_model=Input,
    handler=handler,
)

"""get_company_profile — business description, sector, industry, market cap."""

from pydantic import Field

from pb_ai.assistant.tools.base import Symbol, Tool, ToolContext, ToolInput, ToolOutput

_MAX_DESCRIPTION = 800


class Input(ToolInput):
    symbol: Symbol = Field(description="Ticker symbol")


class Output(ToolOutput):
    symbol: str
    name: str | None
    sector: str | None
    industry: str | None
    exchange: str | None
    country: str | None
    website: str | None
    market_cap: float | None
    description: str | None
    retrieved_at: str
    source: str


async def handler(inp: Input, ctx: ToolContext) -> Output:
    p = await ctx.backend.profile(inp.symbol)
    description = p.description
    if description and len(description) > _MAX_DESCRIPTION:
        description = description[:_MAX_DESCRIPTION].rstrip() + "…"
    return Output(
        symbol=p.symbol,
        name=p.name,
        sector=p.sector,
        industry=p.industry,
        exchange=p.exchange,
        country=p.country,
        website=p.website,
        market_cap=p.market_cap,
        description=description,
        retrieved_at=p.retrieved_at.isoformat(),
        source=p.source,
    )


TOOL = Tool(
    name="get_company_profile",
    description="Company profile: name, sector, industry, exchange, market cap, and description.",
    input_model=Input,
    handler=handler,
)

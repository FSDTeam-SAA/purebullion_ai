"""get_signals — Pure Bullion's PUBLISHED signals, exactly as stored. Read-only (AGENTS.md §6.3)."""

from typing import Literal

from pydantic import BaseModel, Field

from pb_ai.assistant.tools.base import Symbol, Tool, ToolContext, ToolInput, ToolOutput
from pb_ai.providers.backend_models import RuleHits, Signal


class Input(ToolInput):
    symbol: Symbol | None = Field(default=None, description="Only signals for this ticker")
    status: Literal["NEW", "OPEN", "CLOSED"] | None = None
    signal_id: str | None = Field(
        default=None, max_length=32, description="A specific signal id, e.g. PB-2481"
    )
    limit: int = Field(default=10, ge=1, le=20)


class SignalRow(BaseModel):
    signal_id: str | None
    symbol: str | None
    company_name: str | None
    asset_type: str | None
    side: str | None
    direction: str | None
    status: str | None
    entry: float | None
    target: float | None
    stop: float | None
    last_exit: float | None
    return_pct: float | None
    risk_reward: str | None
    typical_hold: str | None
    generated_at_et: str | None
    closed_at_et: str | None
    rationale_title: str | None
    rule_hits: RuleHits


class Counts(BaseModel):
    new: int
    open: int
    closed: int


class Output(ToolOutput):
    signals: list[SignalRow]
    counts: Counts | None = None
    note: str = (
        "Published by Pure Bullion's rule-based methodology; identical for all members. "
        "Report levels exactly as given."
    )


def to_row(s: Signal, ctx: ToolContext) -> SignalRow:
    return SignalRow(
        signal_id=s.signal_id,
        symbol=s.symbol,
        company_name=s.company_name,
        asset_type=s.asset_type,
        side=s.type,
        direction=s.direction,
        status=s.status,
        entry=s.entry,
        target=s.target,
        stop=s.stop_loss,
        last_exit=s.last_exit,
        return_pct=s.return_pct,
        risk_reward=s.risk_reward,
        typical_hold=s.typical_hold,
        generated_at_et=ctx.et(s.opened_at),
        closed_at_et=ctx.et(s.closed_at),
        rationale_title=s.rationale_title,
        rule_hits=s.rule_hits,
    )


async def handler(inp: Input, ctx: ToolContext) -> Output:
    if inp.signal_id:
        signal = await ctx.backend.signal(inp.signal_id.strip().upper())
        return Output(signals=[to_row(signal, ctx)])
    data = await ctx.backend.signals(status=inp.status, symbol=inp.symbol, limit=inp.limit)
    return Output(
        signals=[to_row(s, ctx) for s in data.items],
        counts=Counts(new=data.counts.new, open=data.counts.open, closed=data.counts.closed),
    )


TOOL = Tool(
    name="get_signals",
    description=(
        "Pure Bullion's published signals (NEW, OPEN, CLOSED) with side, entry, target, stop, "
        "status, generation time and rule hits. Filter by symbol, status, or signal_id. "
        "counts covers all statuses for the same filters."
    ),
    input_model=Input,
    handler=handler,
)

"""In-memory fakes for every external provider. Used by tests and `LLM_PROVIDER=fake`."""

import hashlib
import json
import math
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pb_ai.core.errors import DataUnavailableError, NotFoundError, PBError, SymbolNotFoundError
from pb_ai.providers.backend_models import (
    CompanyProfile,
    Earnings,
    MarketOverview,
    MoverDirection,
    Movers,
    NewsCategory,
    NewsList,
    PriceHistory,
    Quote,
    QuoteBatch,
    Signal,
    SignalList,
    SignalStatus,
)
from pb_ai.providers.llm import (
    ChatMessage,
    Completion,
    StreamDone,
    StreamEvent,
    TextDelta,
    ToolCall,
    ToolCallsReady,
    ToolSpec,
    Usage,
)

# ─── Backend data ────────────────────────────────────────────────────────


@dataclass
class FakeBackendDataClient:
    """Returns whatever was configured; raises `errors[method]` if set.

    Unconfigured data raises DataUnavailableError, like the real backend does.
    """

    overview: MarketOverview | None = None
    quotes_by_symbol: dict[str, Quote] = field(default_factory=dict)
    history_by_symbol: dict[str, PriceHistory] = field(default_factory=dict)
    profiles: dict[str, CompanyProfile] = field(default_factory=dict)
    movers_by_direction: dict[str, Movers] = field(default_factory=dict)
    earnings_by_symbol: dict[str, Earnings] = field(default_factory=dict)
    earnings_calendar: Earnings | None = None
    news_list: NewsList | None = None
    signal_list: SignalList | None = None
    errors: dict[str, PBError] = field(default_factory=dict)
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)

    @classmethod
    def from_fixtures(cls, directory: Path) -> "FakeBackendDataClient":
        """Load `<endpoint>.json` envelope fixtures (mirroring the backend's examples)."""

        def data(name: str) -> Any:
            body = json.loads((directory / f"{name}.json").read_text(encoding="utf-8"))
            return body["data"]

        quote = Quote.model_validate(data("quote_AAPL"))
        history = PriceHistory.model_validate(data("history_AAPL"))
        profile = CompanyProfile.model_validate(data("profile_AAPL"))
        return cls(
            overview=MarketOverview.model_validate(data("market_overview")),
            quotes_by_symbol={quote.symbol: quote},
            history_by_symbol={history.symbol: history},
            profiles={profile.symbol: profile},
            movers_by_direction={
                "gainers": Movers.model_validate(data("movers_gainers")),
                "losers": Movers.model_validate(data("movers_losers")),
            },
            earnings_by_symbol={"AAPL": Earnings.model_validate(data("earnings_AAPL"))},
            earnings_calendar=Earnings.model_validate(data("earnings_range")),
            news_list=NewsList.model_validate(data("news")),
            signal_list=SignalList.model_validate(data("signals")),
        )

    def _record(self, method: str, **kwargs: Any) -> None:
        self.calls.append((method, kwargs))
        if method in self.errors:
            raise self.errors[method]

    async def market_overview(self) -> MarketOverview:
        self._record("market_overview")
        if self.overview is None:
            raise DataUnavailableError("Market data is currently unavailable")
        return self.overview

    async def quote(self, symbol: str) -> Quote:
        self._record("quote", symbol=symbol)
        if symbol not in self.quotes_by_symbol:
            raise SymbolNotFoundError(f"Symbol not found: {symbol}")
        return self.quotes_by_symbol[symbol]

    async def quotes(self, symbols: list[str]) -> QuoteBatch:
        self._record("quotes", symbols=symbols)
        items = [self.quotes_by_symbol[s] for s in symbols if s in self.quotes_by_symbol]
        if not items:
            raise DataUnavailableError("Market data is currently unavailable")
        return QuoteBatch(
            items=items,
            missing=[s for s in symbols if s not in self.quotes_by_symbol],
            source="twelvedata",
            is_delayed=True,
            as_of=min(q.as_of for q in items),
        )

    async def history(self, symbol: str, interval: str, outputsize: int) -> PriceHistory:
        self._record("history", symbol=symbol, interval=interval, outputsize=outputsize)
        if symbol not in self.history_by_symbol:
            raise DataUnavailableError(f"No price history available for {symbol}")
        return self.history_by_symbol[symbol]

    async def profile(self, symbol: str) -> CompanyProfile:
        self._record("profile", symbol=symbol)
        if symbol not in self.profiles:
            raise SymbolNotFoundError(f"Symbol not found: {symbol}")
        return self.profiles[symbol]

    async def movers(self, direction: MoverDirection, limit: int = 10) -> Movers:
        self._record("movers", direction=direction, limit=limit)
        if direction not in self.movers_by_direction:
            raise DataUnavailableError("Market data is currently unavailable")
        return self.movers_by_direction[direction]

    async def earnings_for_symbol(self, symbol: str) -> Earnings:
        self._record("earnings_for_symbol", symbol=symbol)
        if symbol not in self.earnings_by_symbol:
            raise DataUnavailableError(f"Earnings unavailable for {symbol}")
        return self.earnings_by_symbol[symbol]

    async def earnings_range(self, from_date: str, to_date: str) -> Earnings:
        self._record("earnings_range", from_date=from_date, to_date=to_date)
        if self.earnings_calendar is None:
            raise DataUnavailableError("Earnings calendar unavailable")
        return self.earnings_calendar

    async def news(
        self,
        *,
        symbol: str | None = None,
        category: NewsCategory | None = None,
        since: str | None = None,
        limit: int = 20,
    ) -> NewsList:
        self._record("news", symbol=symbol, category=category, since=since, limit=limit)
        if self.news_list is None:
            raise DataUnavailableError("Database is currently unavailable")
        items = [n for n in self.news_list.items if symbol is None or symbol in n.related_symbols][
            :limit
        ]
        return NewsList(items=items, count=len(items))

    async def signals(
        self,
        *,
        status: SignalStatus | None = None,
        symbol: str | None = None,
        opened_since: str | None = None,
        closed_since: str | None = None,
        limit: int = 50,
    ) -> SignalList:
        self._record("signals", status=status, symbol=symbol, limit=limit)
        if self.signal_list is None:
            raise DataUnavailableError("Database is currently unavailable")
        items = [
            s
            for s in self.signal_list.items
            if (status is None or s.status == status) and (symbol is None or s.symbol == symbol)
        ][:limit]
        return SignalList(items=items, counts=self.signal_list.counts)

    async def signal(self, signal_id: str) -> Signal:
        self._record("signal", signal_id=signal_id)
        for s in self.signal_list.items if self.signal_list else []:
            if s.signal_id == signal_id:
                return s
        raise NotFoundError(f"Signal not found: {signal_id}")


# ─── LLM ─────────────────────────────────────────────────────────────────


def fake_tool_call(name: str, arguments: dict[str, Any], call_id: str | None = None) -> ToolCall:
    return ToolCall(call_id or f"call_{name}", name, json.dumps(arguments))


@dataclass
class FakeLLMProvider:
    """Scripted LLM.

    `stream_script`: one entry per `stream_chat` call — either answer text (streamed in
    word-sized deltas) or a list of tool calls. `completions`: one text per `complete` call.
    When a script runs out, a neutral fallback answer is returned.
    """

    stream_script: list[str | list[ToolCall]] = field(default_factory=list)
    completions: list[str] = field(default_factory=list)
    stream_requests: list[list[ChatMessage]] = field(default_factory=list)
    complete_requests: list[list[ChatMessage]] = field(default_factory=list)
    model_name: str = "fake-model"

    async def stream_chat(
        self, messages: Sequence[ChatMessage], *, model: str, tools: Sequence[ToolSpec]
    ) -> AsyncIterator[StreamEvent]:
        self.stream_requests.append(list(messages))
        step: str | list[ToolCall] = (
            self.stream_script.pop(0) if self.stream_script else "I can help with market research."
        )
        if isinstance(step, str):
            for i, word in enumerate(step.split(" ")):
                yield TextDelta(word if i == 0 else " " + word)
        else:
            yield ToolCallsReady(step)
        yield StreamDone(Usage(10, 5), model or self.model_name)

    async def complete(
        self, messages: Sequence[ChatMessage], *, model: str, json_output: bool = False
    ) -> Completion:
        self.complete_requests.append(list(messages))
        text = self.completions.pop(0) if self.completions else "{}"
        return Completion(text, Usage(20, 10), model or self.model_name)


# ─── Embeddings ──────────────────────────────────────────────────────────


class FakeEmbeddingProvider:
    """Deterministic bag-of-words hashing embedder, so similar texts score higher."""

    def __init__(self, dimensions: int = 1536) -> None:
        self._dimensions = dimensions
        self.calls: list[list[str]] = []

    @property
    def dimensions(self) -> int:
        return self._dimensions

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        return [self._vector(t) for t in texts]

    def _vector(self, text: str) -> list[float]:
        vec = [0.0] * self._dimensions
        for word in text.lower().split():
            digest = hashlib.sha256(word.strip(".,;:!?()").encode()).digest()
            vec[int.from_bytes(digest[:4], "big") % self._dimensions] += 1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

"""Client for the backend team's internal AI data API (NestJS, `/api/v1/internal/ai`).

This is the ONLY source of market, news, earnings, and signal data for this service.
Never add a vendor SDK or scraper as a workaround (AGENTS.md §2).

Wire format: success → `{statusCode, success: true, message, data, responseTime}`;
error → `{statusCode, success: false, code, message, errorSources}`.
"""

import asyncio
import json
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, Protocol, TypeVar
from urllib.parse import quote

import httpx
from pydantic import BaseModel, ValidationError

from pb_ai.config import Settings
from pb_ai.core.errors import (
    DataUnavailableError,
    InvalidRequestError,
    NotFoundError,
    PBError,
    SymbolNotFoundError,
)
from pb_ai.core.logging import get_logger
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
from pb_ai.providers.cache import Cache, NullCache

log = get_logger(__name__)

M = TypeVar("M", bound=BaseModel)
Params = Mapping[str, str | int | None]


class BackendDataClient(Protocol):
    async def market_overview(self) -> MarketOverview: ...

    async def quote(self, symbol: str) -> Quote: ...

    async def quotes(self, symbols: list[str]) -> QuoteBatch: ...

    async def history(self, symbol: str, interval: str, outputsize: int) -> PriceHistory: ...

    async def profile(self, symbol: str) -> CompanyProfile: ...

    async def movers(self, direction: MoverDirection, limit: int = 10) -> Movers: ...

    async def earnings_for_symbol(self, symbol: str) -> Earnings: ...

    async def earnings_range(self, from_date: str, to_date: str) -> Earnings: ...

    async def news(
        self,
        *,
        symbol: str | None = None,
        category: NewsCategory | None = None,
        since: str | None = None,
        limit: int = 20,
    ) -> NewsList: ...

    async def signals(
        self,
        *,
        status: SignalStatus | None = None,
        symbol: str | None = None,
        opened_since: str | None = None,
        closed_since: str | None = None,
        limit: int = 50,
    ) -> SignalList: ...

    async def signal(self, signal_id: str) -> Signal: ...


def create_http_client(settings: Settings) -> httpx.AsyncClient:
    """One shared AsyncClient for the process (created in the app lifespan)."""
    return httpx.AsyncClient(
        base_url=settings.backend_api_base_url.rstrip("/"),
        headers={
            "Authorization": f"Bearer {settings.backend_api_token.get_secret_value()}",
            "Accept": "application/json",
        },
        timeout=httpx.Timeout(settings.backend_api_timeout_s),
    )


class HttpBackendDataClient:
    def __init__(
        self,
        http: httpx.AsyncClient,
        settings: Settings,
        cache: Cache | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._http = http
        self._settings = settings
        self._cache = cache or NullCache()
        self._sleep = sleep

    # ─── Endpoints ───────────────────────────────────────────────────────

    async def market_overview(self) -> MarketOverview:
        return await self._get(
            "/market-overview", {}, MarketOverview, self._settings.cache_ttl_overview_s
        )

    async def quote(self, symbol: str) -> Quote:
        return await self._get(
            f"/quote/{_path(symbol)}", {}, Quote, self._settings.cache_ttl_quote_s
        )

    async def quotes(self, symbols: list[str]) -> QuoteBatch:
        return await self._get(
            "/quotes",
            {"symbols": ",".join(symbols)},
            QuoteBatch,
            self._settings.cache_ttl_quote_s,
        )

    async def history(self, symbol: str, interval: str, outputsize: int) -> PriceHistory:
        return await self._get(
            f"/history/{_path(symbol)}",
            {"interval": interval, "outputsize": outputsize},
            PriceHistory,
            self._settings.cache_ttl_history_s,
        )

    async def profile(self, symbol: str) -> CompanyProfile:
        return await self._get(
            f"/profile/{_path(symbol)}", {}, CompanyProfile, self._settings.cache_ttl_profile_s
        )

    async def movers(self, direction: MoverDirection, limit: int = 10) -> Movers:
        return await self._get(
            "/movers",
            {"direction": direction, "limit": limit},
            Movers,
            self._settings.cache_ttl_quote_s,
        )

    async def earnings_for_symbol(self, symbol: str) -> Earnings:
        return await self._get(
            "/earnings", {"symbol": symbol}, Earnings, self._settings.cache_ttl_earnings_s
        )

    async def earnings_range(self, from_date: str, to_date: str) -> Earnings:
        return await self._get(
            "/earnings",
            {"from": from_date, "to": to_date},
            Earnings,
            self._settings.cache_ttl_earnings_s,
        )

    async def news(
        self,
        *,
        symbol: str | None = None,
        category: NewsCategory | None = None,
        since: str | None = None,
        limit: int = 20,
    ) -> NewsList:
        params = {"symbol": symbol, "category": category, "since": since, "limit": limit}
        return await self._get("/news", params, NewsList, self._settings.cache_ttl_news_s)

    async def signals(
        self,
        *,
        status: SignalStatus | None = None,
        symbol: str | None = None,
        opened_since: str | None = None,
        closed_since: str | None = None,
        limit: int = 50,
    ) -> SignalList:
        params = {
            "status": status,
            "symbol": symbol,
            "openedSince": opened_since,
            "closedSince": closed_since,
            "limit": limit,
        }
        return await self._get("/signals", params, SignalList, self._settings.cache_ttl_signals_s)

    async def signal(self, signal_id: str) -> Signal:
        return await self._get(
            f"/signals/{_path(signal_id)}", {}, Signal, self._settings.cache_ttl_signals_s
        )

    # ─── Transport ───────────────────────────────────────────────────────

    async def _get(self, path: str, params: Params, model: type[M], ttl_s: int) -> M:
        query = {k: str(v) for k, v in params.items() if v is not None}
        cache_key = (
            "pb_ai:backend:" + path + "?" + "&".join(f"{k}={query[k]}" for k in sorted(query))
        )

        cached = await self._cache.get(cache_key)
        if cached is not None:
            try:
                return model.model_validate_json(cached)
            except ValidationError:
                pass  # stale shape after a deploy — refetch

        data = await self._request(path, query)
        try:
            result = model.model_validate(data)
        except ValidationError as exc:
            log.warning("backend_contract_mismatch", path=path, errors=exc.error_count())
            raise DataUnavailableError("Data is currently unavailable") from exc

        await self._cache.set(cache_key, json.dumps(data), ttl_s)
        return result

    async def _request(self, path: str, query: dict[str, str]) -> Any:
        attempts = self._settings.backend_api_max_retries + 1
        for attempt in range(attempts):
            last = attempt == attempts - 1
            try:
                response = await self._http.get(path, params=query)
            except httpx.TransportError:  # includes timeouts
                log.warning("backend_transport_error", path=path, attempt=attempt)
                if last:
                    raise DataUnavailableError("Data is currently unavailable") from None
                await self._sleep(_backoff(attempt))
                continue

            if response.status_code >= 500 and not last and _is_retryable(response):
                log.warning("backend_5xx", path=path, status=response.status_code, attempt=attempt)
                await self._sleep(_backoff(attempt))
                continue

            return _unwrap(path, response)

        raise DataUnavailableError("Data is currently unavailable")  # pragma: no cover


def _path(segment: str) -> str:
    return quote(segment, safe="")


def _backoff(attempt: int) -> float:
    return float(0.25 * (2**attempt))


def _error_body(response: httpx.Response) -> tuple[str | None, str]:
    try:
        body = response.json()
    except ValueError:
        return None, "Data is currently unavailable"
    if not isinstance(body, dict):
        return None, "Data is currently unavailable"
    code = body.get("code")
    message = body.get("message")
    return (
        code if isinstance(code, str) else None,
        message if isinstance(message, str) else "Data is currently unavailable",
    )


def _is_retryable(response: httpx.Response) -> bool:
    # A 503 DATA_UNAVAILABLE is the backend's definitive "no data" answer (vendor plan,
    # credits, outage already handled upstream). Retrying only burns vendor credits.
    code, _ = _error_body(response)
    return code != "DATA_UNAVAILABLE"


def _unwrap(path: str, response: httpx.Response) -> Any:
    status = response.status_code
    if status == 200:
        try:
            body = response.json()
        except ValueError:
            raise DataUnavailableError("Data is currently unavailable") from None
        if not isinstance(body, dict) or body.get("success") is not True or "data" not in body:
            raise DataUnavailableError("Data is currently unavailable")
        return body["data"]

    code, message = _error_body(response)
    error: PBError
    if status == 404 and code == "SYMBOL_NOT_FOUND":
        error = SymbolNotFoundError(message)
    elif status == 404:
        error = NotFoundError(message)
    elif status == 400:
        error = InvalidRequestError(message)
    elif status in (401, 403):
        # Misconfigured BACKEND_API_TOKEN — loud in logs, "unavailable" to users.
        log.error("backend_auth_failed", path=path, status=status)
        error = DataUnavailableError("Data is currently unavailable")
    else:
        log.warning("backend_error", path=path, status=status, code=code)
        error = DataUnavailableError(message)
    raise error

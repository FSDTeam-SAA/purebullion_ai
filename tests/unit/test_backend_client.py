import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import respx

from pb_ai.config import Settings
from pb_ai.core.errors import (
    DataUnavailableError,
    InvalidRequestError,
    NotFoundError,
    SymbolNotFoundError,
)
from pb_ai.providers.backend_client import HttpBackendDataClient, create_http_client
from pb_ai.providers.cache import InMemoryCache
from tests.conftest import FIXTURES

BASE = "http://backend.test/api/v1/internal/ai"


def fixture(name: str) -> Any:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


async def _no_sleep(_: float) -> None:
    return None


@pytest.fixture
async def client(settings: Settings) -> AsyncIterator[HttpBackendDataClient]:
    http = create_http_client(settings)
    yield HttpBackendDataClient(http, settings, InMemoryCache(), sleep=_no_sleep)
    await http.aclose()


@respx.mock
async def test_quote_unwraps_envelope_and_sends_token(client: HttpBackendDataClient) -> None:
    route = respx.get(f"{BASE}/quote/AAPL").respond(200, json=fixture("quote_AAPL"))
    quote = await client.quote("AAPL")
    assert quote.price == 343.91
    assert quote.percent_change == pytest.approx(-1.098556)
    assert quote.is_delayed is True
    assert quote.as_of.isoformat() == "2026-10-26T19:59:00+00:00"
    assert route.calls.last.request.headers["Authorization"] == "Bearer backend-token"


@respx.mock
async def test_responses_are_cached(client: HttpBackendDataClient) -> None:
    route = respx.get(f"{BASE}/profile/AAPL").respond(200, json=fixture("profile_AAPL"))
    first = await client.profile("AAPL")
    second = await client.profile("AAPL")
    assert first == second
    assert first.market_cap == 5019084443800
    assert route.call_count == 1


@respx.mock
async def test_all_fixture_shapes_parse(client: HttpBackendDataClient) -> None:
    respx.get(f"{BASE}/market-overview").respond(200, json=fixture("market_overview"))
    respx.get(f"{BASE}/history/AAPL").respond(200, json=fixture("history_AAPL"))
    respx.get(f"{BASE}/movers").respond(200, json=fixture("movers_gainers"))
    respx.get(f"{BASE}/earnings", params={"symbol": "AAPL"}).respond(
        200, json=fixture("earnings_AAPL")
    )
    respx.get(f"{BASE}/earnings", params={"from": "2026-10-27"}).respond(
        200, json=fixture("earnings_range")
    )
    respx.get(f"{BASE}/news").respond(200, json=fixture("news"))
    respx.get(f"{BASE}/signals").respond(200, json=fixture("signals"))
    respx.get(f"{BASE}/signals/PB-2481").respond(200, json=fixture("signal_PB-2481"))

    overview = await client.market_overview()
    assert overview.market_status.exchange == "NYSE"
    history = await client.history("AAPL", "1day", 3)
    assert len(history.bars) == 3
    movers = await client.movers("gainers", 5)
    assert movers.items[0].symbol == "XOM"
    assert (await client.earnings_for_symbol("AAPL")).items[0].time == "AMC"
    assert (await client.earnings_range("2026-10-27", "2026-10-31")).from_date == "2026-10-27"
    assert (await client.news(symbol="AAPL")).items[0].is_desk_publication
    signals = await client.signals(status="OPEN")
    assert signals.counts.open == 2
    signal = await client.signal("PB-2481")
    assert signal.stop_loss == 173.3
    assert signal.rule_hits.condition_details is not None


@respx.mock
async def test_signal_query_params_use_backend_names(client: HttpBackendDataClient) -> None:
    route = respx.get(f"{BASE}/signals").respond(200, json=fixture("signals"))
    await client.signals(status="OPEN", opened_since="2026-10-20T00:00:00Z", limit=5)
    params = route.calls.last.request.url.params
    assert params["status"] == "OPEN"
    assert params["openedSince"] == "2026-10-20T00:00:00Z"
    assert params["limit"] == "5"
    assert "symbol" not in params


@respx.mock
async def test_503_data_unavailable_is_not_retried(client: HttpBackendDataClient) -> None:
    route = respx.get(f"{BASE}/market-overview").respond(
        503, json=fixture("error_503_data_unavailable")
    )
    with pytest.raises(DataUnavailableError):
        await client.market_overview()
    assert route.call_count == 1


@respx.mock
async def test_other_5xx_retried_then_succeeds(client: HttpBackendDataClient) -> None:
    route = respx.get(f"{BASE}/quote/AAPL").mock(
        side_effect=[httpx.Response(502), httpx.Response(200, json=fixture("quote_AAPL"))]
    )
    assert (await client.quote("AAPL")).price == 343.91
    assert route.call_count == 2


@respx.mock
async def test_timeouts_retried_then_unavailable(client: HttpBackendDataClient) -> None:
    route = respx.get(f"{BASE}/quote/AAPL").mock(side_effect=httpx.ConnectTimeout("slow"))
    with pytest.raises(DataUnavailableError):
        await client.quote("AAPL")
    assert route.call_count == 3  # 1 + 2 retries


@pytest.mark.parametrize(
    ("status", "name", "error"),
    [
        (404, "error_404_symbol_not_found", SymbolNotFoundError),
        (404, "error_404_signal_not_found", NotFoundError),
        (400, "error_400_invalid_symbol", InvalidRequestError),
        (401, "error_401_unauthorized", DataUnavailableError),
    ],
)
@respx.mock
async def test_error_codes_map_to_domain_errors(
    client: HttpBackendDataClient, status: int, name: str, error: type[Exception]
) -> None:
    route = respx.get(f"{BASE}/quote/ZZZZ").respond(status, json=fixture(name))
    with pytest.raises(error):
        await client.quote("ZZZZ")
    assert route.call_count == 1


@respx.mock
async def test_contract_mismatch_is_unavailable(client: HttpBackendDataClient) -> None:
    respx.get(f"{BASE}/quote/AAPL").respond(
        200, json={"success": True, "data": {"symbol": "AAPL", "price": None}}
    )
    with pytest.raises(DataUnavailableError):
        await client.quote("AAPL")


@respx.mock
async def test_success_false_is_unavailable(client: HttpBackendDataClient) -> None:
    respx.get(f"{BASE}/quote/AAPL").respond(200, json={"success": False, "message": "x"})
    with pytest.raises(DataUnavailableError):
        await client.quote("AAPL")


@respx.mock
async def test_path_segments_are_escaped(client: HttpBackendDataClient) -> None:
    route = respx.get(f"{BASE}/signals/..%2Fquote%2FAAPL").respond(
        404, json=fixture("error_404_signal_not_found")
    )
    with pytest.raises(NotFoundError):
        await client.signal("../quote/AAPL")
    assert route.called

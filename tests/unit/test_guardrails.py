import datetime as dt

import pytest

from pb_ai.assistant import guardrails
from pb_ai.assistant.guardrails import GroundingSet, check_output, ungrounded_numbers

QUOTE = {
    "symbol": "AAPL",
    "price": 343.91,
    "change": -3.82001,
    "percent_change": -1.098556,
    "volume": 42667300,
    "market_cap": 5019084443800,
    "as_of": "2026-10-26T19:59:00+00:00",
    "as_of_et": "Mon, Oct 26, 2026 3:59 PM ET",
}


@pytest.fixture
def grounding() -> GroundingSet:
    g = GroundingSet()
    g.add_json(QUOTE)
    return g


@pytest.mark.parametrize(
    "text",
    [
        "AAPL last traded at $343.91 as of 3:59 PM ET on Oct 26, 2026.",
        "It fell 1.10% (down $3.82) on the day.",
        "Shares are down -1.1%, at about $344.",
        "Volume was 42.67M shares, or roughly 42.7 million.",
        "Apple's market cap is about $5.02 trillion ($5.0T).",
        "The S&P 500 and the 50-day moving average are reference points; RSI(14) too.",
        "Here are 3 things to watch:\n1. Earnings\n2. News",
        "Data as of 15:59 on 2026-10-26.",
    ],
)
def test_grounded_text_passes(text: str, grounding: GroundingSet) -> None:
    assert ungrounded_numbers(text, grounding) == []


@pytest.mark.parametrize(
    ("text", "bad"),
    [
        ("AAPL trades at $350.12.", "$350.12"),
        ("It gained 2.5% today.", "2.5%"),
        ("Volume was 51 million shares.", "51 million"),
        ("Analysts see a target of 400.", "400"),
    ],
)
def test_ungrounded_numbers_flagged(text: str, bad: str, grounding: GroundingSet) -> None:
    assert ungrounded_numbers(text, grounding) == [bad]


def test_numbers_in_strings_and_timestamps_are_grounded() -> None:
    g = GroundingSet()
    g.add_json({"risk_reward": "1 : 2.44", "detail": "volume 1.9x average"})
    g.add_timestamp(dt.datetime(2026, 10, 23, 14, 30, tzinfo=dt.UTC))
    assert ungrounded_numbers("Risk/reward 1 : 2.44 on 1.9x volume, 10:30 AM ET.", g) == []


def test_booleans_and_none_are_ignored() -> None:
    g = GroundingSet()
    g.add_json({"open": True, "x": None})
    assert g.values == set()


@pytest.mark.parametrize(
    "message",
    [
        "Should I buy NVDA right now?",
        "how much should I invest in SPY",
        "Is now a good time to sell TSLA?",
        "Is AAPL a good buy?",
        "What's the right position size for me?",
        "Where should I set my stop on MSFT?",
    ],
)
def test_advice_requests_detected(message: str) -> None:
    assert guardrails.is_advice_request(message)


@pytest.mark.parametrize(
    "message",
    ["What's MSFT trading at?", "Why is NVDA moving today?", "Explain what a stop-loss is"],
)
def test_research_questions_are_not_advice(message: str) -> None:
    assert not guardrails.is_advice_request(message)


@pytest.mark.parametrize(
    "message",
    ["Make me a signal for TSLA", "give me a buy signal on AMD", "Is there an upcoming signal?"],
)
def test_signal_requests_detected(message: str) -> None:
    assert guardrails.is_signal_request(message)


def test_signal_question_is_not_signal_request() -> None:
    assert not guardrails.is_signal_request("What does the NVDA signal's rule hits mean?")


@pytest.mark.parametrize(
    "text",
    [
        "You should buy NVDA now.",
        "I'd buy here.",
        "This is a sure thing.",
        "The stock will go up after earnings.",
    ],
)
def test_advice_language_flagged(text: str) -> None:
    assert guardrails.find_advice_language(text)


@pytest.mark.parametrize(
    "text",
    [
        "I can't tell you whether you should buy NVDA, but here is the data.",
        "No one can say if it will go up.",
        "MSFT reports earnings after the close.",
    ],
)
def test_negated_or_neutral_language_passes(text: str) -> None:
    assert guardrails.find_advice_language(text) == []


def test_check_output_collects_flags(grounding: GroundingSet) -> None:
    result = check_output(["You should buy at $300.55.", "Fine: $343.91"], grounding)
    assert not result.ok
    assert result.flags == ["ungrounded_number:$300.55", "advice_language:You should buy"]
    assert "300.55" in result.describe()

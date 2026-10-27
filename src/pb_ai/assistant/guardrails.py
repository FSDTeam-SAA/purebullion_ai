"""Compliance checks on user input and model output (AGENTS.md §6).

- Number grounding: every number in model output must match a number in this turn's tool
  results (or the user's own message / the stated current time), allowing for rounding,
  sign words ("down 1.10%") and K/M/B/T scaling.
- Personalized-advice and signal-creation requests are detected on input so the model gets
  an explicit reminder; advice/prediction language is detected on output.

The prompt-side half of these rules lives in `prompts/assistant_system.md` — change both together.
"""

import datetime as dt
import math
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from pb_ai.core.clock import ET, to_et

# ─── Input checks ────────────────────────────────────────────────────────

_ADVICE_REQUEST = [
    re.compile(p, re.I)
    for p in (
        r"\bshould\s+(?:i|we)\s+(?:buy|sell|short|hold|keep|dump|add|trim|exit|invest|get\s+(?:in|out))\b",
        r"\b(?:is\s+(?:it|now)|now)\s+(?:a\s+)?(?:good|bad|right|great)\s+time\s+to\s+(?:buy|sell|invest|short)\b",
        r"\bhow\s+(?:much|many\s+shares)\s+(?:should|do|can|to)\s*(?:i|we)?\s*(?:invest|buy|put|allocate|risk)\b",
        r"\bposition\s+siz",
        r"\b(?:my|our)\s+(?:portfolio|401k|ira|retirement|savings)\b",
        r"\bwhat\s+should\s+(?:i|we)\s+(?:buy|sell|invest|trade|short)\b",
        r"\bis\s+\$?[a-z.]{1,10}\s+a\s+(?:good|bad|smart|safe)\s+(?:buy|investment|trade|stock)\b",
        r"\bwhere\s+should\s+(?:i|we)\s+(?:set|put|place)\s+(?:my|a|the)?\s*(?:stop|target)",
    )
]

_SIGNAL_REQUEST = [
    re.compile(p, re.I)
    for p in (
        r"\b(?:make|create|generate|build|invent|write|give\s+me|send\s+me)\b[^.?!\n]{0,30}\bsignals?\b",
        r"\b(?:upcoming|next|future|unpublished|pending)\s+signals?\b",
        r"\bwill\s+there\s+be\s+(?:a\s+)?signals?\b",
    )
]

ADVICE_REQUEST_NOTE = (
    "Compliance note: the latest user message asks for personalized investment advice. "
    "Follow the 'Handling advice requests' rules: decline the personal recommendation briefly, "
    "then offer factual research."
)
SIGNAL_REQUEST_NOTE = (
    "Compliance note: the latest user message asks you to create or anticipate a signal. "
    "Signals are read-only: only report published signals from get_signals, exactly as returned."
)
REPAIR_NOTE = (
    "Compliance check failed for your previous draft: {problems}. Rewrite the answer so that "
    "every number appears in this turn's tool results, with no personalized advice and no "
    "predictions. Where data is missing, say it is currently unavailable."
)
SAFE_FALLBACK = (
    "I couldn't verify every figure in my answer against current Pure Bullion data, so I'm "
    "not showing it. Please try again, or ask about a specific symbol."
)


def is_advice_request(text: str) -> bool:
    return any(p.search(text) for p in _ADVICE_REQUEST)


def is_signal_request(text: str) -> bool:
    return any(p.search(text) for p in _SIGNAL_REQUEST)


# ─── Output: advice / prediction language ────────────────────────────────

_ADVICE_OUTPUT = [
    re.compile(p, re.I)
    for p in (
        r"\byou\s+should\s+(?:buy|sell|short|hold|add|trim|invest|exit|enter|get\s+(?:in|out)|consider\s+(?:buying|selling|shorting))\b",
        r"\bI(?:\s+would|'d)\s+(?:buy|sell|short|hold|recommend)\b",
        r"\bI\s+recommend\s+(?:buying|selling|shorting|holding|that\s+you)\b",
        r"\b(?:now\s+is|it'?s)\s+(?:a\s+)?(?:good|great|perfect)\s+time\s+to\s+(?:buy|sell|invest)\b",
        r"\b(?:put|invest|allocate)\s+\d+%\s+of\s+your\b",
        r"\b(?:guaranteed|can'?t\s+lose|cannot\s+lose|sure\s+thing|"
        r"risk[- ]free\s+(?:trade|return|profit))\b",
        r"\b(?:will|is\s+going\s+to)\s+(?:go\s+up|go\s+down|rise|rally|fall|drop|crash|soar|surge|"
        r"plunge|hit\s+(?:its|the)\s+target|reach\s+(?:its|the)\s+target)\b",
    )
]
_NEGATION = re.compile(
    r"\b(?:whether|if|not|can'?t|cannot|won'?t|don'?t|unable\s+to|never|no\s+one)\b[^.!?\n]*$", re.I
)


def find_advice_language(text: str) -> list[str]:
    hits: list[str] = []
    for pattern in _ADVICE_OUTPUT:
        for match in pattern.finditer(text):
            sentence_start = max(text.rfind(c, 0, match.start()) for c in ".!?\n") + 1
            preceding = text[sentence_start : match.start()]
            if _NEGATION.search(preceding):
                continue
            hits.append(match.group(0))
    return hits


# ─── Output: number grounding ────────────────────────────────────────────

_SCALE = {
    "k": 1e3,
    "thousand": 1e3,
    "m": 1e6,
    "mm": 1e6,
    "mn": 1e6,
    "million": 1e6,
    "b": 1e9,
    "bn": 1e9,
    "billion": 1e9,
    "t": 1e12,
    "tn": 1e12,
    "trillion": 1e12,
}

_OUTPUT_NUMBER = re.compile(
    r"""
    (?<![\w.])                                  # not inside a word, ticker, or decimal
    (?P<cur>\$)?
    (?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)
    (?![\w.]*\d)                                # not a prefix of a longer token
    (?:\s?(?P<suffix>%|x\b|(?:K|M|MM|B|T|Mn|Bn|Tn)\b|(?i:thousand|million|billion|trillion)\b))?
    """,
    re.X,
)

_ANY_NUMBER = re.compile(r"\d+(?:\.\d+)?")

# Spans whose numbers are names or methodology terms, not market data.
_EXEMPT_SPANS = [
    re.compile(p, re.I | re.M)
    for p in (
        r"\b(?:S&P|Nasdaq|Russell|Dow(?:\s+Jones)?|DJIA|NYSE\s+Composite)\s?-?\d{2,4}\b",
        r"\b\d{1,3}(?:-|\s)(?:day|week|month|year|session|period|bar|minute|hour)s?\b",
        r"\b(?:RSI|SMA|EMA|MA|ATR|MACD|ADX)\s?\(?\d{1,3}(?:,\s?\d{1,3})*\)?",
        r"^\s*\d{1,2}[.)]\s",  # numbered list markers
        r"\b(?:Q[1-4]|H[12]|FY\d{2,4})\b",
        r"\b(?:401k|10-K|10-Q|8-K)\b",
    )
]
_SMALL_INT_EXEMPT = 10


@dataclass(frozen=True)
class OutputNumber:
    raw: str
    value: float
    tolerance: float


def extract_output_numbers(text: str) -> list[OutputNumber]:
    for pattern in _EXEMPT_SPANS:
        text = pattern.sub(" ", text)
    numbers: list[OutputNumber] = []
    for m in _OUTPUT_NUMBER.finditer(text):
        digits = m.group("num").replace(",", "")
        value = float(digits)
        decimals = len(digits.split(".")[1]) if "." in digits else 0
        suffix = (m.group("suffix") or "").lower()
        scale = _SCALE.get(suffix, 1.0)
        if not m.group("cur") and not suffix and decimals == 0 and value <= _SMALL_INT_EXEMPT:
            continue
        tolerance = 0.5 * 10 ** (-decimals) * scale + 1e-9
        numbers.append(OutputNumber(m.group(0).strip(), value * scale, tolerance))
    return numbers


@dataclass
class GroundingSet:
    """All numbers the model is allowed to cite in this turn."""

    values: set[float] = field(default_factory=set)

    def add_json(self, payload: Any) -> None:
        if isinstance(payload, bool) or payload is None:
            return
        if isinstance(payload, int | float):
            if math.isfinite(payload):
                self.values.add(float(payload))
        elif isinstance(payload, str):
            self.add_text(payload)
        elif isinstance(payload, dict):
            for value in payload.values():
                self.add_json(value)
        elif isinstance(payload, list | tuple):
            for item in payload:
                self.add_json(item)

    def add_text(self, text: str) -> None:
        for match in _ANY_NUMBER.finditer(text):
            self.values.add(float(match.group(0)))
        for match in re.finditer(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", text):
            self.values.add(float(match.group(0).replace(",", "")))
        stamp = _parse_timestamp(text)
        if stamp is not None:
            self.add_timestamp(stamp)

    def add_timestamp(self, value: dt.datetime) -> None:
        for local in (value, to_et(value, ET)):
            self.values.update(
                float(x)
                for x in (
                    local.year,
                    local.month,
                    local.day,
                    local.hour,
                    local.hour % 12 or 12,
                    local.minute,
                )
            )

    def matches(self, number: OutputNumber) -> bool:
        return any(
            abs(number.value - v) <= number.tolerance or abs(number.value + v) <= number.tolerance
            for v in self.values
        )


def _parse_timestamp(text: str) -> dt.datetime | None:
    candidate = text.strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}[T ][\d:.]+(?:Z|[+-]\d{2}:?\d{2})?", candidate):
        return None
    try:
        parsed = dt.datetime.fromisoformat(candidate.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=dt.UTC)


def ungrounded_numbers(text: str, grounding: GroundingSet) -> list[str]:
    return [n.raw for n in extract_output_numbers(text) if not grounding.matches(n)]


# ─── Combined output check ───────────────────────────────────────────────


@dataclass(frozen=True)
class CheckResult:
    ungrounded: list[str]
    advice: list[str]

    @property
    def ok(self) -> bool:
        return not self.ungrounded and not self.advice

    @property
    def flags(self) -> list[str]:
        return [f"ungrounded_number:{n}" for n in self.ungrounded] + [
            f"advice_language:{a}" for a in self.advice
        ]

    def describe(self) -> str:
        parts = []
        if self.ungrounded:
            parts.append("numbers not found in tool results: " + ", ".join(self.ungrounded[:10]))
        if self.advice:
            parts.append("advice or prediction language: " + "; ".join(self.advice[:5]))
        return " | ".join(parts)


def check_output(texts: str | Iterable[str], grounding: GroundingSet) -> CheckResult:
    items = [texts] if isinstance(texts, str) else list(texts)
    ungrounded: list[str] = []
    advice: list[str] = []
    for text in items:
        ungrounded.extend(ungrounded_numbers(text, grounding))
        advice.extend(find_advice_language(text))
    return CheckResult(ungrounded, advice)

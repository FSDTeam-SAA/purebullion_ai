"""Disclaimer handling. The disclaimer is appended by code — never by the model (AGENTS.md §6.4).

Do not remove or reword DISCLAIMER without client sign-off.
"""

# PENDING client/legal sign-off (AGENTS.md §12 "Final disclaimer wording").
# Placeholder text — replace with the approved wording and bump DISCLAIMER_VERSION.
DISCLAIMER_VERSION = "placeholder-2026-10-27"
DISCLAIMER = (
    "Pure Bullion provides market data and research for informational and educational "
    "purposes only. It is not personalized investment advice or a recommendation to buy, "
    "sell, or hold any security. Trading involves risk, including possible loss of principal."
)

SEPARATOR = "\n\n---\n"


def disclaimer_suffix() -> str:
    return SEPARATOR + DISCLAIMER


def append_disclaimer(text: str) -> str:
    """Append the disclaimer exactly once."""
    body = strip_disclaimer(text).rstrip()
    return body + disclaimer_suffix()


def strip_disclaimer(text: str) -> str:
    suffix = disclaimer_suffix()
    return text[: -len(suffix)] if text.endswith(suffix) else text

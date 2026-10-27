"""Tool registry: exposes tool JSON schemas to the LLM and executes tool calls safely.

Tool failures never raise into the agent loop — they become a structured `error` payload
so the model can say the data is unavailable instead of inventing numbers.
"""

import json
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from pb_ai.assistant.tools import (
    company_profile,
    earnings,
    knowledge,
    market_overview,
    news,
    price_history,
    quote,
    signals,
)
from pb_ai.assistant.tools.base import Tool, ToolContext
from pb_ai.core.errors import (
    DataUnavailableError,
    InvalidRequestError,
    NotFoundError,
    PBError,
    SymbolNotFoundError,
)
from pb_ai.core.logging import get_logger
from pb_ai.providers.llm import ToolSpec

log = get_logger(__name__)


@dataclass(frozen=True)
class ToolResult:
    name: str
    ok: bool
    payload: dict[str, Any]

    def to_message_content(self) -> str:
        return json.dumps(self.payload, ensure_ascii=False, separators=(",", ":"))


class ToolRegistry:
    def __init__(self, tools: list[Tool[Any, Any]]) -> None:
        self._tools = {t.name: t for t in tools}

    @property
    def names(self) -> list[str]:
        return list(self._tools)

    def specs(self) -> list[ToolSpec]:
        return [ToolSpec(t.name, t.description, t.json_schema()) for t in self._tools.values()]

    async def execute(self, name: str, arguments: str, ctx: ToolContext) -> ToolResult:
        tool = self._tools.get(name)
        if tool is None:
            return _error(name, "unknown_tool", f"No tool named {name}")
        try:
            args = tool.input_model.model_validate_json(arguments or "{}")
        except ValidationError as exc:
            problems = "; ".join(e["msg"] for e in exc.errors(include_url=False)[:3])
            return _error(name, "invalid_arguments", problems)

        try:
            output = await tool.handler(args, ctx)
        except SymbolNotFoundError as exc:
            return _error(name, "symbol_not_found", exc.message)
        except NotFoundError as exc:
            return _error(name, "not_found", exc.message)
        except InvalidRequestError as exc:
            return _error(name, "invalid_request", exc.message)
        except DataUnavailableError:
            return _error(name, "data_unavailable", "This data is currently unavailable.")
        except PBError as exc:
            log.warning("tool_failed", tool=name, code=exc.code)
            return _error(name, "data_unavailable", "This data is currently unavailable.")
        except Exception as exc:
            log.exception("tool_crashed", tool=name, error=type(exc).__name__)
            return _error(name, "data_unavailable", "This data is currently unavailable.")

        return ToolResult(name, True, output.model_dump(mode="json"))


def _error(name: str, code: str, message: str) -> ToolResult:
    return ToolResult(name, False, {"error": code, "message": message})


DEFAULT_TOOLS: list[Tool[Any, Any]] = [
    market_overview.TOOL,
    quote.TOOL,
    price_history.TOOL,
    company_profile.TOOL,
    news.TOOL,
    earnings.TOOL,
    signals.TOOL,
    knowledge.TOOL,
]


def default_registry() -> ToolRegistry:
    return ToolRegistry(DEFAULT_TOOLS)

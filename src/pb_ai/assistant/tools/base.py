"""Shared types for assistant tools."""

import datetime as dt
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated, Any, Protocol
from zoneinfo import ZoneInfo

from pydantic import AfterValidator, BaseModel, ConfigDict

from pb_ai.core.clock import format_et
from pb_ai.providers.backend_client import BackendDataClient

_SYMBOL = re.compile(r"^[A-Z][A-Z.\-]{0,9}$")


@dataclass(frozen=True)
class KnowledgeHit:
    title: str
    content_type: str
    url: str | None
    excerpt: str
    score: float


class KnowledgeSearcher(Protocol):
    async def search(self, query: str, limit: int) -> list[KnowledgeHit]: ...


@dataclass(frozen=True)
class ToolContext:
    backend: BackendDataClient
    knowledge: KnowledgeSearcher
    now: dt.datetime
    tz: ZoneInfo

    def et(self, value: dt.datetime | None) -> str | None:
        return format_et(value, self.tz) if value is not None else None


class ToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class ToolOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _normalize_symbol(value: str) -> str:
    symbol = value.strip().upper().lstrip("$")
    if not _SYMBOL.fullmatch(symbol):
        raise ValueError(f"invalid ticker symbol: {value!r}")
    return symbol


Symbol = Annotated[str, AfterValidator(_normalize_symbol)]


@dataclass(frozen=True)
class Tool[I: ToolInput, O: ToolOutput]:
    name: str
    description: str
    input_model: type[I]
    handler: Callable[[I, ToolContext], Awaitable[O]]

    def json_schema(self) -> dict[str, Any]:
        schema = self.input_model.model_json_schema(by_alias=True)
        schema.pop("title", None)
        return schema


def round_or_none(value: float | None, digits: int = 4) -> float | None:
    return round(value, digits) if value is not None else None

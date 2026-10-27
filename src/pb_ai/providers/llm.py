"""LLM provider interface + OpenAI implementation.

The rest of the code only sees the provider-neutral types defined here.
"""

from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, cast

import openai
from openai import AsyncOpenAI
from openai.types.chat import ChatCompletionMessageParam, ChatCompletionToolParam

from pb_ai.config import Settings
from pb_ai.core.errors import LLMError
from pb_ai.core.logging import get_logger

log = get_logger(__name__)

Role = Literal["system", "user", "assistant", "tool"]


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str  # raw JSON string from the model


@dataclass
class ChatMessage:
    role: Role
    content: str | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_call_id: str | None = None


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0

    def __add__(self, other: "Usage") -> "Usage":
        return Usage(
            self.input_tokens + other.input_tokens, self.output_tokens + other.output_tokens
        )


@dataclass(frozen=True)
class TextDelta:
    text: str


@dataclass(frozen=True)
class ToolCallsReady:
    calls: list[ToolCall]


@dataclass(frozen=True)
class StreamDone:
    usage: Usage
    model: str


StreamEvent = TextDelta | ToolCallsReady | StreamDone


@dataclass(frozen=True)
class Completion:
    text: str
    usage: Usage
    model: str


class LLMProvider(Protocol):
    def stream_chat(
        self, messages: Sequence[ChatMessage], *, model: str, tools: Sequence[ToolSpec]
    ) -> AsyncIterator[StreamEvent]:
        """Yield TextDelta*, then at most one ToolCallsReady, then exactly one StreamDone."""
        ...

    async def complete(
        self, messages: Sequence[ChatMessage], *, model: str, json_output: bool = False
    ) -> Completion: ...


class OpenAIProvider:
    def __init__(self, client: AsyncOpenAI, temperature: float) -> None:
        self._client = client
        self._temperature = temperature

    @classmethod
    def from_settings(cls, settings: Settings) -> "OpenAIProvider":
        client = AsyncOpenAI(
            api_key=settings.openai_api_key.get_secret_value(),
            base_url=settings.openai_base_url,
            timeout=settings.llm_timeout_s,
        )
        return cls(client, settings.llm_temperature)

    async def stream_chat(
        self, messages: Sequence[ChatMessage], *, model: str, tools: Sequence[ToolSpec]
    ) -> AsyncIterator[StreamEvent]:
        partial: dict[int, dict[str, str]] = {}
        usage = Usage()
        resolved_model = model
        try:
            stream = await self._client.chat.completions.create(
                model=model,
                messages=_to_openai_messages(messages),
                tools=[_to_openai_tool(t) for t in tools] if tools else openai.omit,
                temperature=self._temperature,
                stream=True,
                stream_options={"include_usage": True},
            )
            async for chunk in stream:
                resolved_model = chunk.model or resolved_model
                if chunk.usage is not None:
                    usage = Usage(chunk.usage.prompt_tokens, chunk.usage.completion_tokens)
                for choice in chunk.choices:
                    delta = choice.delta
                    if delta.content:
                        yield TextDelta(delta.content)
                    for tc in delta.tool_calls or []:
                        slot = partial.setdefault(tc.index, {"id": "", "name": "", "args": ""})
                        if tc.id:
                            slot["id"] = tc.id
                        if tc.function and tc.function.name:
                            slot["name"] += tc.function.name
                        if tc.function and tc.function.arguments:
                            slot["args"] += tc.function.arguments
        except openai.OpenAIError as exc:
            log.error("llm_stream_failed", error=type(exc).__name__)
            raise LLMError("The assistant is temporarily unavailable") from exc

        if partial:
            yield ToolCallsReady(
                [
                    ToolCall(s["id"], s["name"], s["args"] or "{}")
                    for _, s in sorted(partial.items())
                ]
            )
        yield StreamDone(usage, resolved_model)

    async def complete(
        self, messages: Sequence[ChatMessage], *, model: str, json_output: bool = False
    ) -> Completion:
        try:
            response = await self._client.chat.completions.create(
                model=model,
                messages=_to_openai_messages(messages),
                temperature=self._temperature,
                response_format={"type": "json_object"} if json_output else openai.omit,
            )
        except openai.OpenAIError as exc:
            log.error("llm_complete_failed", error=type(exc).__name__)
            raise LLMError("The content generator is temporarily unavailable") from exc

        text = response.choices[0].message.content if response.choices else None
        usage = (
            Usage(response.usage.prompt_tokens, response.usage.completion_tokens)
            if response.usage
            else Usage()
        )
        return Completion(text or "", usage, response.model or model)


def _to_openai_tool(tool: ToolSpec) -> ChatCompletionToolParam:
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description,
            "parameters": tool.parameters,
        },
    }


def _to_openai_messages(messages: Sequence[ChatMessage]) -> list[ChatCompletionMessageParam]:
    out: list[dict[str, Any]] = []
    for m in messages:
        item: dict[str, Any] = {"role": m.role, "content": m.content}
        if m.role == "assistant" and m.tool_calls:
            item["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {"name": tc.name, "arguments": tc.arguments},
                }
                for tc in m.tool_calls
            ]
        if m.role == "tool":
            item["tool_call_id"] = m.tool_call_id
        out.append(item)
    return cast("list[ChatCompletionMessageParam]", out)

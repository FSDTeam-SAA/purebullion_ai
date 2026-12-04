"""Research Assistant tool-calling loop with streaming.

One turn: system prompt + history + user message → LLM rounds (tool calls executed between
rounds) → guardrail check on the full answer.

If the streamed answer fails the guardrails it is regenerated once (non-streamed); the
client receives a `ReplaceEvent` with the final text either way it is replaced.
"""

import asyncio
import datetime as dt
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from typing import Any

from pb_ai.assistant import guardrails
from pb_ai.assistant.registry import ToolRegistry, ToolResult
from pb_ai.assistant.reply_format import preview_text, render_reply
from pb_ai.assistant.tools.base import ToolContext
from pb_ai.core.clock import format_et, market_session
from pb_ai.prompts import Prompt
from pb_ai.providers.llm import (
    ChatMessage,
    LLMProvider,
    StreamDone,
    TextDelta,
    ToolCall,
    ToolCallsReady,
    Usage,
)

# ─── Events ──────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class TokenEvent:
    text: str
    display_delta: str = ""


@dataclass(frozen=True)
class ToolEvent:
    name: str
    status: str  # "started" | "completed" | "failed"


@dataclass(frozen=True)
class ReplaceEvent:
    text: str


@dataclass
class TurnResult:
    content: str  # final answer after guardrail checks
    model_output: str  # the model's own streamed text, before any repair
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    tool_results: list[dict[str, Any]] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    model: str = ""
    replaced: bool = False


@dataclass(frozen=True)
class TurnComplete:
    result: TurnResult


AgentEvent = TokenEvent | ToolEvent | ReplaceEvent | TurnComplete


# ─── Agent ───────────────────────────────────────────────────────────────


class ResearchAssistant:
    def __init__(
        self,
        llm: LLMProvider,
        registry: ToolRegistry,
        prompt: Prompt,
        *,
        max_tool_rounds: int = 6,
    ) -> None:
        self._llm = llm
        self._registry = registry
        self._prompt = prompt
        self._max_tool_rounds = max_tool_rounds

    @property
    def prompt_version(self) -> str:
        return self._prompt.version

    def system_prompt(self, now: dt.datetime, tier: str, ctx: ToolContext) -> str:
        return self._prompt.render(
            current_datetime_et=format_et(now, ctx.tz),
            market_status=market_session(now, ctx.tz),
            user_tier=tier,
        )

    async def run(
        self,
        *,
        user_message: str,
        history: Sequence[ChatMessage],
        tier: str,
        model: str,
        ctx: ToolContext,
    ) -> AsyncIterator[AgentEvent]:
        messages: list[ChatMessage] = [
            ChatMessage("system", self.system_prompt(ctx.now, tier, ctx)),
            *history,
        ]
        flags: list[str] = []
        if guardrails.is_advice_request(user_message):
            flags.append("input:advice_request")
            messages.append(ChatMessage("system", guardrails.ADVICE_REQUEST_NOTE))
        if guardrails.is_signal_request(user_message):
            flags.append("input:signal_request")
            messages.append(ChatMessage("system", guardrails.SIGNAL_REQUEST_NOTE))
        messages.append(ChatMessage("user", user_message))

        grounding = guardrails.GroundingSet()
        grounding.add_text(user_message)
        grounding.add_timestamp(ctx.now)

        result = TurnResult(content="", model_output="", flags=flags, model=model)
        draft = ""
        preview = ""

        for round_no in range(self._max_tool_rounds + 1):
            # Final round gets no tools, forcing a text answer.
            tools = self._registry.specs() if round_no < self._max_tool_rounds else []
            round_text: list[str] = []
            calls: list[ToolCall] = []
            async for event in self._llm.stream_chat(messages, model=model, tools=tools):
                if isinstance(event, TextDelta):
                    round_text.append(event.text)
                    draft += event.text
                    delta = ""
                    if any(char.isspace() for char in event.text):
                        candidate = preview_text(draft)
                        if (
                            len(candidate) > len(preview)
                            and candidate.startswith(preview)
                            and guardrails.check_output(candidate, grounding).ok
                        ):
                            delta = candidate[len(preview) :]
                            preview = candidate
                    yield TokenEvent(event.text, delta)
                elif isinstance(event, ToolCallsReady):
                    calls = event.calls
                elif isinstance(event, StreamDone):
                    result.usage = result.usage + event.usage
                    result.model = event.model
            if not calls:
                break

            messages.append(ChatMessage("assistant", "".join(round_text) or None, calls))
            for call in calls:
                yield ToolEvent(call.name, "started")
            outcomes = await asyncio.gather(
                *(self._registry.execute(c.name, c.arguments, ctx) for c in calls)
            )
            for call, outcome in zip(calls, outcomes, strict=True):
                grounding.add_json(outcome.payload)
                result.tool_calls.append(
                    {"id": call.id, "name": call.name, "arguments": call.arguments}
                )
                result.tool_results.append(
                    {"id": call.id, "name": call.name, "ok": outcome.ok, "payload": outcome.payload}
                )
                messages.append(_tool_message(call, outcome))
                yield ToolEvent(call.name, "completed" if outcome.ok else "failed")

        draft = draft.strip()
        result.model_output = draft
        result.content = draft
        display = render_reply(draft).text
        check = guardrails.check_output(display, grounding)
        if not display or not check.ok:
            result.flags.extend(check.flags or ["empty_output"])
            result.content = await self._repair(messages, draft, check, grounding, model, result)
            result.replaced = True
            yield ReplaceEvent(result.content)

        yield TurnComplete(result)

    async def _repair(
        self,
        messages: list[ChatMessage],
        draft: str,
        check: guardrails.CheckResult,
        grounding: guardrails.GroundingSet,
        model: str,
        result: TurnResult,
    ) -> str:
        problems = check.describe() or "the draft was empty"
        repair_messages = [
            *messages,
            ChatMessage("assistant", draft or "(no answer)"),
            ChatMessage(
                "system",
                guardrails.REPAIR_NOTE.format(problems=problems)
                + " Omit unsupported figures and keep the verified facts. For a news summary, "
                "summarize the supported developments in words where possible.",
            ),
        ]
        completion = await self._llm.complete(repair_messages, model=model)
        result.usage = result.usage + completion.usage
        repaired = completion.text.strip()
        display = render_reply(repaired).text
        recheck = guardrails.check_output(display, grounding)
        if display and recheck.ok:
            result.flags.append("repaired")
            return repaired
        result.flags.extend(f"repair_{f}" for f in recheck.flags)
        result.flags.append("fallback")
        return guardrails.SAFE_FALLBACK


def _tool_message(call: ToolCall, outcome: ToolResult) -> ChatMessage:
    return ChatMessage("tool", outcome.to_message_content(), tool_call_id=call.id)

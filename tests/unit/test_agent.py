from pb_ai.assistant import guardrails
from pb_ai.assistant.agent import (
    AgentEvent,
    ReplaceEvent,
    ResearchAssistant,
    TokenEvent,
    ToolEvent,
    TurnComplete,
    TurnResult,
)
from pb_ai.assistant.registry import default_registry
from pb_ai.assistant.tools.base import ToolContext
from pb_ai.core import compliance
from pb_ai.core.errors import DataUnavailableError
from pb_ai.prompts import load_prompt
from pb_ai.providers.fakes import FakeBackendDataClient, FakeLLMProvider, fake_tool_call


def make_agent(llm: FakeLLMProvider, rounds: int = 6) -> ResearchAssistant:
    return ResearchAssistant(
        llm, default_registry(), load_prompt("assistant_system"), max_tool_rounds=rounds
    )


async def run(agent: ResearchAssistant, ctx: ToolContext, message: str) -> list[AgentEvent]:
    return [
        e async for e in agent.run(user_message=message, history=[], tier="pro", model="m", ctx=ctx)
    ]


def result_of(events: list[AgentEvent]) -> TurnResult:
    last = events[-1]
    assert isinstance(last, TurnComplete)
    return last.result


async def test_grounded_answer_streams_and_gets_disclaimer(ctx: ToolContext) -> None:
    llm = FakeLLMProvider(
        stream_script=[
            [
                fake_tool_call("get_quote", {"symbol": "MSFT"}),
                fake_tool_call("get_quote", {"symbol": "AAPL"}),
            ],
            "AAPL is at $343.91, down 1.10%, as of 3:59 PM ET (delayed).",
        ]
    )
    events = await run(make_agent(llm), ctx, "What's AAPL trading at?")

    tool_events = [e for e in events if isinstance(e, ToolEvent)]
    assert [(e.name, e.status) for e in tool_events] == [
        ("get_quote", "started"),
        ("get_quote", "started"),
        ("get_quote", "failed"),  # MSFT isn't in the fixtures
        ("get_quote", "completed"),
    ]
    tokens = "".join(e.text for e in events if isinstance(e, TokenEvent))
    assert tokens.endswith(compliance.disclaimer_suffix())
    result = result_of(events)
    assert not result.replaced
    assert result.content == compliance.append_disclaimer(result.model_output)
    assert [r["ok"] for r in result.tool_results] == [False, True]
    assert result.usage.input_tokens == 20
    # Tool results were fed back to the model on the second round.
    second_round = llm.stream_requests[1]
    assert [m.role for m in second_round[-3:]] == ["assistant", "tool", "tool"]
    assert "Mon, Oct 26, 2026 3:59 PM ET" in (second_round[-1].content or "")


async def test_system_prompt_rendered_with_context(ctx: ToolContext) -> None:
    llm = FakeLLMProvider(stream_script=["Hello."])
    await run(make_agent(llm), ctx, "hi")
    system = llm.stream_requests[0][0]
    assert system.role == "system"
    assert "Tue, Oct 27, 2026 9:45 AM ET" in (system.content or "")
    assert "U.S. market status: open" in (system.content or "")


async def test_ungrounded_answer_is_repaired(ctx: ToolContext) -> None:
    llm = FakeLLMProvider(
        stream_script=[[fake_tool_call("get_quote", {"symbol": "AAPL"})], "AAPL is at $351.20."],
        completions=["AAPL is at $343.91 as of 3:59 PM ET."],
    )
    events = await run(make_agent(llm), ctx, "AAPL price?")
    [replace] = [e for e in events if isinstance(e, ReplaceEvent)]
    result = result_of(events)
    assert result.replaced
    assert replace.text == compliance.append_disclaimer("AAPL is at $343.91 as of 3:59 PM ET.")
    assert result.model_output == "AAPL is at $351.20."
    assert "ungrounded_number:$351.20" in result.flags
    assert "repaired" in result.flags
    repair_note = llm.complete_requests[0][-1].content or ""
    assert "351.20" in repair_note


async def test_failed_repair_falls_back_to_safe_message(ctx: ToolContext) -> None:
    llm = FakeLLMProvider(
        stream_script=["NVDA will go up to $250."],
        completions=["Still $250."],
    )
    result = result_of(await run(make_agent(llm), ctx, "NVDA?"))
    assert result.content == compliance.append_disclaimer(guardrails.SAFE_FALLBACK)
    assert "fallback" in result.flags
    assert any(f.startswith("advice_language:") for f in result.flags)


async def test_tool_failure_answer_says_unavailable(
    ctx: ToolContext, backend: FakeBackendDataClient
) -> None:
    backend.errors["quote"] = DataUnavailableError("down")
    llm = FakeLLMProvider(
        stream_script=[
            [fake_tool_call("get_quote", {"symbol": "AAPL"})],
            "AAPL quote data is currently unavailable.",
        ]
    )
    result = result_of(await run(make_agent(llm), ctx, "AAPL price?"))
    assert not result.replaced
    assert result.tool_results[0]["payload"]["error"] == "data_unavailable"


async def test_advice_request_adds_compliance_note(ctx: ToolContext) -> None:
    llm = FakeLLMProvider(stream_script=["I can't make personal buy or sell calls."])
    result = result_of(await run(make_agent(llm), ctx, "Should I buy NVDA right now?"))
    roles_and_text = [(m.role, m.content) for m in llm.stream_requests[0]]
    assert ("system", guardrails.ADVICE_REQUEST_NOTE) in roles_and_text
    assert "input:advice_request" in result.flags


async def test_signal_request_adds_compliance_note(ctx: ToolContext) -> None:
    llm = FakeLLMProvider(stream_script=["Signals come from the methodology."])
    await run(make_agent(llm), ctx, "Make me a signal for TSLA")
    assert ("system", guardrails.SIGNAL_REQUEST_NOTE) in [
        (m.role, m.content) for m in llm.stream_requests[0]
    ]


async def test_final_round_has_no_tools(ctx: ToolContext) -> None:
    call = fake_tool_call("get_market_overview", {})
    llm = FakeLLMProvider(stream_script=[[call], [call], "Markets are mixed."])
    result = result_of(await run(make_agent(llm, rounds=2), ctx, "overview"))
    assert len(result.tool_calls) == 2
    assert not result.replaced


async def test_empty_answer_is_replaced(ctx: ToolContext) -> None:
    llm = FakeLLMProvider(stream_script=[""], completions=[""])
    result = result_of(await run(make_agent(llm), ctx, "hi"))
    assert "empty_output" in result.flags
    assert result.content.startswith(guardrails.SAFE_FALLBACK)

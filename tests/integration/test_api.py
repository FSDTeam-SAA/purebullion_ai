import json
from typing import Any

import httpx
import pytest

from pb_ai.container import Container
from pb_ai.core import compliance
from pb_ai.db.repositories import (
    InMemoryContentRepository,
    InMemoryConversationRepository,
    MessageRecord,
)
from pb_ai.providers.fakes import FakeLLMProvider, fake_tool_call
from tests.conftest import SERVICE_TOKEN, auth_headers
from tests.unit.test_content import GOOD_RATIONALE, briefing_json


def parse_sse(body: str) -> list[tuple[str, dict[str, Any]]]:
    events = []
    for block in body.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines())
        events.append((lines["event"], json.loads(lines["data"])))
    return events


async def chat(
    client: httpx.AsyncClient, message: str, **kwargs: Any
) -> tuple[int, list[tuple[str, dict[str, Any]]]]:
    headers = kwargs.pop("headers", auth_headers())
    response = await client.post("/v1/chat", json={"message": message, **kwargs}, headers=headers)
    if response.headers.get("content-type", "").startswith("text/event-stream"):
        return response.status_code, parse_sse(response.text)
    return response.status_code, [("json", response.json())]


async def test_health(client: httpx.AsyncClient) -> None:
    assert (await client.get("/health")).json() == {"status": "ok"}
    ready = await client.get("/health/ready")
    assert ready.status_code == 200
    assert ready.json()["checks"] == {"database": True, "redis": True}


@pytest.mark.parametrize(
    "path", ["/v1/chat", "/v1/briefings/generate", "/v1/signals/rationale", "/v1/knowledge/ingest"]
)
async def test_v1_requires_service_token(client: httpx.AsyncClient, path: str) -> None:
    response = await client.post(path, json={}, headers={"Authorization": "Bearer wrong"})
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHORIZED"


async def test_chat_requires_user_headers(client: httpx.AsyncClient) -> None:
    status, [(_, body)] = await chat(
        client, "hi", headers={"Authorization": f"Bearer {SERVICE_TOKEN}"}
    )
    assert status == 400
    assert "X-User-Id" in body["error"]["message"]


async def test_chat_stream_and_audit_log(
    client: httpx.AsyncClient, container: Container, llm: FakeLLMProvider
) -> None:
    llm.stream_script = [
        [fake_tool_call("get_quote", {"symbol": "AAPL"})],
        "AAPL is at $343.91 as of 3:59 PM ET, delayed.",
    ]
    status, events = await chat(client, "What's AAPL trading at?")
    assert status == 200
    names = [e for e, _ in events]
    assert names[0] == "meta"
    assert names[-1] == "done"
    assert ("tool_call", {"name": "get_quote", "status": "completed"}) in events
    text = "".join(d["text"] for e, d in events if e == "token")
    assert text == "AAPL is at $343.91 as of 3:59 PM ET, delayed."

    repo = container.conversations
    assert isinstance(repo, InMemoryConversationRepository)
    user_row, assistant_row = repo.messages
    assert (user_row.role, user_row.content) == ("user", "What's AAPL trading at?")
    assert assistant_row.content == text
    assert assistant_row.tool_results
    assert assistant_row.tool_results[0]["payload"]["price"] == 343.91
    assert assistant_row.prompt_name == "assistant_system"
    assert assistant_row.prompt_version == "1.1.0"
    assert assistant_row.disclaimer_version is None
    assert assistant_row.input_tokens == 20


async def test_conversation_continues_and_history_is_owner_only(
    client: httpx.AsyncClient, llm: FakeLLMProvider
) -> None:
    llm.stream_script = ["First answer.", "Second answer."]
    _, events = await chat(client, "first")
    conv_id = events[0][1]["conversation_id"]
    status, _ = await chat(client, "second", conversation_id=conv_id)
    assert status == 200

    history = [(m.role, m.content) for m in llm.stream_requests[1][1:-1]]
    assert history == [("user", "first"), ("assistant", "First answer.")]

    response = await client.get(f"/v1/chat/conversations/{conv_id}", headers=auth_headers())
    assert response.status_code == 200
    roles = [m["role"] for m in response.json()["messages"]]
    assert roles == ["user", "assistant", "user", "assistant"]

    other = auth_headers(user_id="user-2")
    assert (await client.get(f"/v1/chat/conversations/{conv_id}", headers=other)).status_code == 404
    status, _ = await chat(client, "hijack", conversation_id=conv_id, headers=other)
    assert status == 404


async def test_legacy_chat_footer_is_hidden_without_editing_audit_log(
    client: httpx.AsyncClient, container: Container, llm: FakeLLMProvider
) -> None:
    repo = container.conversations
    assert isinstance(repo, InMemoryConversationRepository)
    user_id = "user-1"
    conv_id = await repo.create_conversation(user_id)
    original = compliance.append_disclaimer("First answer.")
    await repo.append_message(
        MessageRecord(
            conv_id,
            user_id,
            "assistant",
            original,
            disclaimer_version=compliance.DISCLAIMER_VERSION,
        )
    )

    response = await client.get(f"/v1/chat/conversations/{conv_id}", headers=auth_headers())
    assert response.status_code == 200
    [message] = response.json()["messages"]
    assert message["content"] == "First answer."

    llm.stream_script = ["Second answer."]
    status, _ = await chat(client, "Follow up", conversation_id=str(conv_id))
    assert status == 200
    assert llm.stream_requests[0][1].content == "First answer."
    assert repo.messages[0].content == original
    assert repo.messages[0].disclaimer_version == compliance.DISCLAIMER_VERSION


async def test_ungrounded_answer_is_replaced_over_sse(
    client: httpx.AsyncClient, llm: FakeLLMProvider
) -> None:
    llm.stream_script = ["AAPL is at $999.99."]
    llm.completions = ["Quote data was not retrieved, so I can't give a price right now."]
    _, events = await chat(client, "AAPL?")
    [(_, replace)] = [(e, d) for e, d in events if e == "replace"]
    assert replace["text"] == "Quote data was not retrieved, so I can't give a price right now."
    assert events[-1][1]["replaced"] is True


async def test_rate_limit_and_tier_access(client: httpx.AsyncClient) -> None:
    basic = auth_headers(tier="basic")  # limit 3 in test settings
    for _ in range(3):
        assert (await chat(client, "hi", headers=basic))[0] == 200
    status, [(_, body)] = await chat(client, "hi", headers=basic)
    assert status == 429
    assert body["error"]["code"] == "RATE_LIMITED"

    status, [(_, body)] = await chat(client, "hi", headers=auth_headers(tier="free"))
    assert status == 403


async def test_llm_failure_emits_error_event_and_is_audited(
    client: httpx.AsyncClient, container: Container
) -> None:
    from pb_ai.core.errors import LLMError

    class Broken(FakeLLMProvider):
        async def stream_chat(self, *args: Any, **kwargs: Any):  # type: ignore[no-untyped-def,override]
            raise LLMError("The assistant is temporarily unavailable")
            yield  # pragma: no cover

    container.llm = Broken()
    _, events = await chat(client, "hi")
    assert events[-1] == (
        "error",
        {"code": "LLM_UNAVAILABLE", "message": "The assistant is temporarily unavailable"},
    )
    repo = container.conversations
    assert isinstance(repo, InMemoryConversationRepository)
    assert repo.messages[-1].guardrail_flags == ["error:LLM_UNAVAILABLE"]


async def test_generate_briefing(
    client: httpx.AsyncClient, container: Container, llm: FakeLLMProvider
) -> None:
    llm.completions = [briefing_json("SPY slipped 0.34%.")]
    response = await client.post(
        "/v1/briefings/generate",
        json={"briefing_type": "morning_snapshot"},
        headers={"Authorization": f"Bearer {SERVICE_TOKEN}"},
    )
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "draft"
    assert body["disclaimer"] == compliance.DISCLAIMER
    assert body["prompt_version"] == "1.0.0"
    assert isinstance(container.content, InMemoryContentRepository)
    assert len(container.content.items) == 1


async def test_signal_rationale_endpoint(client: httpx.AsyncClient, llm: FakeLLMProvider) -> None:
    headers = {"Authorization": f"Bearer {SERVICE_TOKEN}"}
    llm.completions = [GOOD_RATIONALE]
    response = await client.post(
        "/v1/signals/rationale", json={"signal_id": "PB-2481"}, headers=headers
    )
    assert response.status_code == 200
    assert response.json()["signal_id"] == "PB-2481"

    missing = await client.post(
        "/v1/signals/rationale", json={"signal_id": "PB-0000"}, headers=headers
    )
    assert missing.status_code == 404

    bad = json.dumps({"rationale": "Price will reach 999.", "sms_line": "x"})
    llm.completions = [bad, bad]
    rejected = await client.post(
        "/v1/signals/rationale", json={"signal_id": "PB-2481"}, headers=headers
    )
    assert rejected.status_code == 422
    assert rejected.json()["error"]["code"] == "GUARDRAIL_FAILED"


async def test_knowledge_ingest_is_idempotent(client: httpx.AsyncClient) -> None:
    headers = {"Authorization": f"Bearer {SERVICE_TOKEN}"}
    item = {
        "source_id": "edu-stops",
        "title": "What is a stop-loss?",
        "content_type": "education",
        "content": "A stop-loss is an order that exits a position at a set price.",
    }
    first = await client.post("/v1/knowledge/ingest", json=item, headers=headers)
    assert first.status_code == 200
    assert first.json()["chunks"] == 1
    assert not first.json()["unchanged"]
    second = await client.post("/v1/knowledge/ingest", json=item, headers=headers)
    assert second.json()["unchanged"] is True
    forced = await client.post(
        "/v1/knowledge/ingest", json={**item, "force": True}, headers=headers
    )
    assert forced.json()["unchanged"] is False


async def test_validation_errors_use_error_envelope(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/v1/briefings/generate",
        json={"briefing_type": "hourly"},
        headers={"Authorization": f"Bearer {SERVICE_TOKEN}"},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"

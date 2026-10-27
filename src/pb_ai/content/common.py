"""Helpers shared by the content generators."""

import json
from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel, ValidationError

from pb_ai.assistant.tools.base import KnowledgeHit
from pb_ai.core.errors import LLMError
from pb_ai.providers.llm import ChatMessage, Completion, LLMProvider, Usage

JSON_REPAIR_NOTE = "Your previous reply was not valid JSON for the required schema. {problem}"


class NoKnowledge:
    """Content generators don't use the knowledge base."""

    async def search(self, query: str, limit: int) -> list[KnowledgeHit]:
        return []


def parse_json_model[M: BaseModel](text: str, model: type[M]) -> M:
    raw = text.strip()
    if raw.startswith("```"):
        raw = raw.strip("`").removeprefix("json").strip()
    data: Any = json.loads(raw)
    return model.model_validate(data)


async def complete_json[M: BaseModel](
    llm: LLMProvider,
    messages: Sequence[ChatMessage],
    model_name: str,
    schema: type[M],
) -> tuple[M, Completion, Usage, list[ChatMessage]]:
    """One JSON completion, with a single retry on malformed output.

    Returns the parsed object, the last completion, total usage, and the conversation so far
    (so callers can append a guardrail repair turn).
    """
    convo = list(messages)
    usage = Usage()
    for attempt in range(2):
        completion = await llm.complete(convo, model=model_name, json_output=True)
        usage = usage + completion.usage
        convo.append(ChatMessage("assistant", completion.text))
        try:
            return parse_json_model(completion.text, schema), completion, usage, convo
        except (ValueError, ValidationError) as exc:
            if attempt == 1:
                raise LLMError("The generator returned malformed output") from exc
            problem = str(exc).splitlines()[0][:200]
            convo.append(ChatMessage("user", JSON_REPAIR_NOTE.format(problem=problem)))
    raise LLMError("The generator returned malformed output")  # pragma: no cover

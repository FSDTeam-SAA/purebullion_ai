"""Plain-English rationale for a PUBLISHED signal (prompts/signal_rationale.md).

The signal is read from the backend exactly as stored; this never creates or edits signals.
"""

import json
import re
import uuid
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from pb_ai.assistant import guardrails
from pb_ai.config import Settings
from pb_ai.content.common import complete_json
from pb_ai.core import compliance
from pb_ai.core.errors import GuardrailError
from pb_ai.core.logging import get_logger
from pb_ai.db.repositories import ContentRecord, ContentRepository
from pb_ai.prompts import Prompt
from pb_ai.providers.backend_client import BackendDataClient
from pb_ai.providers.backend_models import Signal
from pb_ai.providers.llm import ChatMessage, LLMProvider

log = get_logger(__name__)

_MAX_RATIONALE_WORDS = 60
_MAX_SMS_CHARS = 100


class RationaleOutput(BaseModel):
    rationale: str
    sms_line: str


@dataclass(frozen=True)
class RationaleResult:
    id: uuid.UUID
    signal_id: str
    rationale: str
    sms_line: str
    disclaimer: str
    flags: list[str]
    model: str
    prompt_version: str


def signal_payload(signal: Signal) -> dict[str, Any]:
    """The signal as the prompt describes it: symbol, side, entry, target, stop,
    generated_at, rule_hits (name + value)."""
    hits: list[dict[str, str]] = []
    rule_hits = signal.rule_hits
    for name, value in (rule_hits.condition_details or {}).items():
        if value:
            hits.append({"name": _humanize(name), "value": value})
    for field_name in (
        "market_condition",
        "price_behavior",
        "momentum",
        "liquidity",
        "risk",
        "setup",
    ):
        value = getattr(rule_hits, field_name)
        if value:
            hits.append({"name": _humanize(field_name), "value": value})
    return {
        "signal_id": signal.signal_id,
        "symbol": signal.symbol,
        "side": signal.type,
        "entry": signal.entry,
        "target": signal.target,
        "stop": signal.stop_loss,
        "generated_at": signal.opened_at.isoformat() if signal.opened_at else None,
        "rule_hits": hits,
    }


def _humanize(name: str) -> str:
    words = re.sub(r"(?<!^)(?=[A-Z])", " ", name).replace("_", " ").lower()
    return words[:1].upper() + words[1:]


class SignalRationaleService:
    def __init__(
        self,
        backend: BackendDataClient,
        llm: LLMProvider,
        repo: ContentRepository,
        settings: Settings,
        prompt: Prompt,
    ) -> None:
        self._backend = backend
        self._llm = llm
        self._repo = repo
        self._settings = settings
        self._prompt = prompt

    async def generate(self, signal_id: str) -> RationaleResult:
        signal = await self._backend.signal(signal_id)
        payload = signal_payload(signal)
        signal_json = json.dumps(payload, ensure_ascii=False, indent=1)
        messages = [ChatMessage("user", self._prompt.render(signal_json=signal_json))]
        model = self._settings.llm_model_content

        output, completion, usage, convo = await complete_json(
            self._llm, messages, model, RationaleOutput
        )
        grounding = guardrails.GroundingSet()
        grounding.add_json(payload)
        problems = _problems(output, grounding)
        flags = list(problems)
        if problems:
            note = guardrails.REPAIR_NOTE.format(problems="; ".join(problems))
            convo.append(ChatMessage("user", note))
            output, completion, more, _ = await complete_json(
                self._llm, convo, model, RationaleOutput
            )
            usage = usage + more
            problems = _problems(output, grounding)
            flags.extend(problems or ["repaired"])

        record = ContentRecord(
            kind="signal_rationale",
            reference_id=payload["signal_id"] or signal_id,
            status="needs_review" if problems else "draft",
            input_data=payload,
            output_data={**output.model_dump(), "disclaimer": compliance.DISCLAIMER},
            model=completion.model,
            prompt_name=self._prompt.name,
            prompt_version=self._prompt.version,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            guardrail_flags=flags,
            disclaimer_version=compliance.DISCLAIMER_VERSION,
        )
        content_id = await self._repo.save(record)
        if problems:
            log.warning("rationale_rejected", signal_id=signal_id, flags=len(problems))
            raise GuardrailError("Generated rationale failed compliance checks", problems)

        return RationaleResult(
            id=content_id,
            signal_id=payload["signal_id"] or signal_id,
            rationale=output.rationale.strip(),
            sms_line=output.sms_line.strip(),
            disclaimer=compliance.DISCLAIMER,
            flags=flags,
            model=completion.model,
            prompt_version=self._prompt.version,
        )


def _problems(output: RationaleOutput, grounding: guardrails.GroundingSet) -> list[str]:
    check = guardrails.check_output([output.rationale, output.sms_line], grounding)
    problems = check.flags
    if len(output.rationale.split()) > _MAX_RATIONALE_WORDS:
        problems.append(f"rationale_over_{_MAX_RATIONALE_WORDS}_words")
    if len(output.sms_line) > _MAX_SMS_CHARS:
        problems.append(f"sms_line_over_{_MAX_SMS_CHARS}_chars")
    if not output.rationale.strip() or not output.sms_line.strip():
        problems.append("empty_field")
    return problems

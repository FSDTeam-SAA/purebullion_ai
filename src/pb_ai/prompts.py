"""Loads versioned prompts from `prompts/*.md` (YAML front matter + body) and renders them."""

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from pb_ai.core.errors import PromptError

PROMPTS_DIR = Path(__file__).resolve().parents[2] / "prompts"

_FRONT_MATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n(.*)\Z", re.S)
_PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")


@dataclass(frozen=True)
class Prompt:
    name: str
    version: str
    description: str
    variables: tuple[str, ...]
    body: str
    output: str | None = None

    def render(self, **values: str) -> str:
        missing = set(self.variables) - values.keys()
        unknown = values.keys() - set(self.variables)
        if missing or unknown:
            raise PromptError(
                f"Prompt {self.name}: missing={sorted(missing)} unknown={sorted(unknown)}"
            )
        # Single pass: values (e.g. news text in input_json) are never re-scanned for
        # placeholders, so injected "{{...}}" stays inert.
        return _PLACEHOLDER.sub(lambda m: values.get(m.group(1), m.group(0)), self.body)


def parse_prompt(text: str, source: str = "<string>") -> Prompt:
    match = _FRONT_MATTER.match(text.replace("\r\n", "\n"))
    if not match:
        raise PromptError(f"{source}: missing YAML front matter")
    meta: Any = yaml.safe_load(match.group(1))
    if not isinstance(meta, dict) or not meta.get("name") or not meta.get("version"):
        raise PromptError(f"{source}: front matter needs `name` and `version`")
    body = match.group(2).strip() + "\n"
    variables = tuple(str(v) for v in meta.get("variables") or [])
    # Declared-but-unused is allowed (e.g. context-only vars); undeclared placeholders are not.
    undeclared = set(_PLACEHOLDER.findall(body)) - set(variables)
    if undeclared:
        raise PromptError(f"{source}: undeclared variables {sorted(undeclared)}")
    return Prompt(
        name=str(meta["name"]),
        version=str(meta["version"]),
        description=str(meta.get("description", "")),
        variables=variables,
        body=body,
        output=str(meta["output"]) if meta.get("output") else None,
    )


@lru_cache
def load_prompt(name: str, directory: Path = PROMPTS_DIR) -> Prompt:
    path = directory / f"{name}.md"
    if not path.is_file():
        raise PromptError(f"Prompt not found: {path}")
    return parse_prompt(path.read_text(encoding="utf-8"), str(path))

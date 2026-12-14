"""A small model interface so the provider can be switched or compared later.

Two operations only: JSON generation constrained to a Pydantic schema, and text embeddings.
"""

import copy
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)
EmbedKind = Literal["document", "query"]


class LLMError(RuntimeError):
    """The model call failed or returned output that does not fit the schema."""


@dataclass
class Usage:
    calls: int = 0
    cached_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    embedded_texts: int = 0
    by_purpose: dict[str, int] = field(default_factory=dict)

    def add(self, purpose: str, *, cached: bool, input_tokens: int = 0, output_tokens: int = 0) -> None:
        self.calls += 1
        self.cached_calls += int(cached)
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens
        self.by_purpose[purpose] = self.by_purpose.get(purpose, 0) + 1


class LLMClient(Protocol):
    provider: str
    model: str
    embedding_model: str
    usage: Usage

    def generate_json(self, *, system: str, prompt: str, schema: type[T], purpose: str) -> T:
        """Return the model's answer parsed into `schema`. Raises LLMError."""
        ...

    def embed(self, texts: list[str], *, kind: EmbedKind) -> list[list[float]]:
        """Return one vector per text, in order."""
        ...


def inline_json_schema(schema: type[BaseModel]) -> dict[str, Any]:
    """Pydantic's JSON schema with every $ref resolved, so the provider sees one flat schema."""
    raw = schema.model_json_schema()
    defs = raw.pop("$defs", {})

    def resolve(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                name = node["$ref"].rsplit("/", 1)[-1]
                merged = {**copy.deepcopy(defs[name]), **{k: v for k, v in node.items() if k != "$ref"}}
                return resolve(merged)
            return {k: resolve(v) for k, v in node.items()}
        if isinstance(node, list):
            return [resolve(v) for v in node]
        return node

    return resolve(raw)

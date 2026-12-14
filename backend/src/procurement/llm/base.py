"""A small model interface so the provider can be switched or compared later.

Three operations: JSON generation constrained to a Pydantic schema, text embeddings, and one
turn of tool calling for the agent loop.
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


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]  # JSON schema of the arguments


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class ToolResult:
    call_id: str
    name: str
    content: str  # JSON text of the tool's result, or the error message
    is_error: bool = False


@dataclass
class ToolTurn:
    """One model turn. `history_items` are appended to the conversation unchanged."""

    calls: list[ToolCall]
    text: str
    history_items: list[dict[str, Any]]
    input_tokens: int = 0
    output_tokens: int = 0  # including thinking
    cached: bool = False


def user_item(text: str) -> dict[str, Any]:
    return {"type": "user_input", "content": [{"type": "text", "text": text}]}


def result_items(results: list[ToolResult]) -> list[dict[str, Any]]:
    return [
        {
            "type": "function_result",
            "call_id": r.call_id,
            "name": r.name,
            "result": r.content,
            "is_error": r.is_error,
        }
        for r in results
    ]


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

    def tool_turn(
        self, *, system: str, history: list[dict[str, Any]], tools: list[ToolSpec], purpose: str
    ) -> ToolTurn:
        """One model turn over the conversation so far; the model may call tools. Raises LLMError."""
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

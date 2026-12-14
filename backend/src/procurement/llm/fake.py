"""An offline stand-in for tests: deterministic answers, no network, no key."""

import hashlib
import math
import re
from collections.abc import Callable

from procurement.llm.base import EmbedKind, LLMError, T, ToolCall, ToolSpec, ToolTurn, Usage

Responder = Callable[[str, str, type], dict | str]


class FakeLLM:
    """`responders` maps a purpose to a function (system, prompt, schema) -> dict or JSON text."""

    provider = "fake"
    model = "fake-model"
    embedding_model = "fake-embedding"

    def __init__(
        self,
        responders: dict[str, Responder] | None = None,
        dims: int = 768,
        agent: "Callable[[list[dict], list[ToolSpec]], ToolTurn] | None" = None,
    ):
        """`agent` scripts tool turns: (history, tools) -> ToolTurn."""
        self.responders = responders or {}
        self.agent = agent
        self.dims = dims
        self.usage = Usage()
        self.prompts: list[tuple[str, str]] = []

    def generate_json(self, *, system: str, prompt: str, schema: type[T], purpose: str) -> T:
        self.prompts.append((purpose, prompt))
        self.usage.add(purpose, cached=False)
        if purpose not in self.responders:
            raise LLMError(f"fake model has no responder for {purpose!r}")
        answer = self.responders[purpose](system, prompt, schema)
        if isinstance(answer, str):
            return schema.model_validate_json(answer)
        return schema.model_validate(answer)

    def embed(self, texts: list[str], *, kind: EmbedKind) -> list[list[float]]:
        """Hashed bag of words: texts that share words get similar vectors."""
        self.usage.embedded_texts += len(texts)
        out = []
        for text in texts:
            vec = [0.0] * self.dims
            for word in re.findall(r"[a-z0-9]+", text.lower()):
                h = int(hashlib.md5(word.encode()).hexdigest(), 16)
                vec[h % self.dims] += 1.0
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            out.append([v / norm for v in vec])
        return out

    def tool_turn(self, *, system: str, history: list[dict], tools: list[ToolSpec], purpose: str) -> ToolTurn:
        self.usage.add(purpose, cached=False, input_tokens=10, output_tokens=5)
        if self.agent is None:
            raise LLMError("fake model has no scripted agent")
        return self.agent(history, tools)


def scripted_turn(calls: list[tuple[str, dict]] | None = None, text: str = "", prefix: str = "c") -> ToolTurn:
    """A turn that calls the given tools (name, arguments) or, with no calls, answers with text."""
    import uuid

    made = [ToolCall(id=f"{prefix}-{uuid.uuid4().hex[:8]}", name=n, arguments=a) for n, a in (calls or [])]
    items = [{"type": "function_call", "id": c.id, "name": c.name, "arguments": c.arguments} for c in made]
    if text:
        items.append({"type": "model_output", "content": [{"type": "text", "text": text}]})
    return ToolTurn(calls=made, text=text, history_items=items, input_tokens=10, output_tokens=5)

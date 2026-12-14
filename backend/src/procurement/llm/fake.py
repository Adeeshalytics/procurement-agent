"""An offline stand-in for tests: deterministic answers, no network, no key."""

import hashlib
import math
import re
from collections.abc import Callable

from procurement.llm.base import EmbedKind, LLMError, T, Usage

Responder = Callable[[str, str, type], dict | str]


class FakeLLM:
    """`responders` maps a purpose to a function (system, prompt, schema) -> dict or JSON text."""

    provider = "fake"
    model = "fake-model"
    embedding_model = "fake-embedding"

    def __init__(self, responders: dict[str, Responder] | None = None, dims: int = 768):
        self.responders = responders or {}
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

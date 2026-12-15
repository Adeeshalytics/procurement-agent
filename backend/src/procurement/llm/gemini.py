"""Google Gemini behind the LLMClient interface.

Generation uses the Interactions API with a JSON response schema and store=False, so the
service keeps no conversation state. Embeddings use models.embed_content. The API key is
read from settings and never logged.
"""

from pydantic import ValidationError

from procurement.config import Settings
from procurement.llm.base import (
    EmbedKind,
    LLMError,
    T,
    ToolCall,
    ToolSpec,
    ToolTurn,
    Usage,
    inline_json_schema,
)
from procurement.llm.cache import DiskCache
from procurement.llm.pacing import Pacer, with_retries

EMBED_BATCH = 50


class GeminiClient:
    provider = "gemini"

    def __init__(self, settings: Settings):
        key = settings.gemini_api_key.get_secret_value()
        if not key:
            raise LLMError("GEMINI_API_KEY is not set in .env")
        from google import genai  # imported lazily so tests never need it
        from google.genai import types

        # timeout is in milliseconds
        self._client = genai.Client(
            api_key=key, http_options=types.HttpOptions(timeout=int(settings.llm_timeout_seconds * 1000))
        )
        self.model = settings.llm_model
        self.embedding_model = settings.embedding_model
        self.dims = settings.embedding_dims
        self.attempts = settings.llm_max_retries + 1
        # hard limit per attempt, in case a stalled connection outlives the HTTP timeout
        self.deadline = settings.llm_timeout_seconds + 30
        self.cache = DiskCache(settings.llm_cache_dir, settings.llm_cache_enabled)
        self.pacer = Pacer(settings.llm_requests_per_minute)
        self.usage = Usage()

    # ------------------------------------------------------------ generation

    def generate_json(self, *, system: str, prompt: str, schema: type[T], purpose: str) -> T:
        json_schema = inline_json_schema(schema)
        key = DiskCache.key(
            op="generate",
            provider=self.provider,
            model=self.model,
            system=system,
            prompt=prompt,
            schema=json_schema,
        )
        cached = self.cache.get(key)
        if cached is not None:
            self.usage.add(purpose, cached=True)
            return _parse(schema, cached["text"], purpose)

        def call():
            return self._client.interactions.create(
                model=self.model,
                input=prompt,
                system_instruction=system,
                response_format={"type": "text", "mime_type": "application/json", "schema": json_schema},
                store=False,
            )

        interaction = with_retries(
            call, attempts=self.attempts, pacer=self.pacer, what=f"generate {purpose}", deadline=self.deadline
        )
        text = interaction.output_text or ""
        usage = interaction.usage
        self.usage.add(
            purpose,
            cached=False,
            input_tokens=getattr(usage, "total_input_tokens", 0) or 0,
            output_tokens=getattr(usage, "total_output_tokens", 0) or 0,
        )
        result = _parse(schema, text, purpose)  # parse before caching: never cache bad output
        self.cache.put(key, {"text": text})
        return result

    # ------------------------------------------------------------ tool calling

    def tool_turn(self, *, system: str, history: list[dict], tools: list[ToolSpec], purpose: str) -> ToolTurn:
        declared = [
            {"type": "function", "name": t.name, "description": t.description, "parameters": t.parameters}
            for t in tools
        ]
        key = DiskCache.key(
            op="tool_turn",
            provider=self.provider,
            model=self.model,
            system=system,
            history=history,
            tools=declared,
        )
        cached = self.cache.get(key)
        if cached is not None:
            self.usage.add(purpose, cached=True)
            return _turn(cached, cached=True)

        def call():
            return self._client.interactions.create(
                model=self.model, input=history, system_instruction=system, tools=declared, store=False
            )

        interaction = with_retries(
            call,
            attempts=self.attempts,
            pacer=self.pacer,
            what=f"tool turn {purpose}",
            deadline=self.deadline,
        )
        if str(interaction.status) not in ("completed", "requires_action"):
            raise LLMError(f"{purpose}: the model stopped with status {interaction.status}")
        usage = interaction.usage
        record = {
            "steps": [
                st.model_dump(mode="json", exclude_none=True, by_alias=True) for st in interaction.steps or []
            ],
            "text": interaction.output_text or "",
            "input_tokens": getattr(usage, "total_input_tokens", 0) or 0,
            "output_tokens": (getattr(usage, "total_output_tokens", 0) or 0)
            + (getattr(usage, "total_thought_tokens", 0) or 0),
        }
        self.usage.add(
            purpose, cached=False, input_tokens=record["input_tokens"], output_tokens=record["output_tokens"]
        )
        turn = _turn(record, cached=False)
        self.cache.put(key, record)
        return turn

    # ------------------------------------------------------------ embeddings

    def embed(self, texts: list[str], *, kind: EmbedKind) -> list[list[float]]:
        from google.genai import types

        out: list[list[float] | None] = [None] * len(texts)
        keys = [
            DiskCache.key(op="embed", model=self.embedding_model, dims=self.dims, kind=kind, text=t)
            for t in texts
        ]
        missing = []
        for i, k in enumerate(keys):
            hit = self.cache.get(k)
            if hit is not None:
                out[i] = hit
            else:
                missing.append(i)
        for start in range(0, len(missing), EMBED_BATCH):
            batch = missing[start : start + EMBED_BATCH]
            # One Content per text: a plain list of strings is embedded as a single input
            contents = [types.Content(parts=[types.Part(text=texts[i])]) for i in batch]

            def call(contents=contents):
                return self._client.models.embed_content(
                    model=self.embedding_model,
                    contents=contents,
                    config=types.EmbedContentConfig(output_dimensionality=self.dims),
                )

            response = with_retries(
                call, attempts=self.attempts, pacer=self.pacer, what="embed", deadline=self.deadline
            )
            vectors = [e.values for e in response.embeddings or []]
            if len(vectors) != len(batch) or any(len(v or []) != self.dims for v in vectors):
                raise LLMError("embedding response does not match the request")
            for i, vec in zip(batch, vectors, strict=True):
                out[i] = list(vec)
                self.cache.put(keys[i], out[i])
            self.usage.add("embed", cached=False)
        self.usage.embedded_texts += len(texts)
        return [v for v in out if v is not None]


def _parse(schema: type[T], text: str, purpose: str) -> T:
    try:
        return schema.model_validate_json(text)
    except ValidationError as exc:
        raise LLMError(
            f"{purpose}: model output does not fit {schema.__name__} ({exc.error_count()} errors)"
        ) from exc


def _turn(record: dict, *, cached: bool) -> ToolTurn:
    calls = [
        ToolCall(id=st["id"], name=st["name"], arguments=st.get("arguments") or {})
        for st in record["steps"]
        if st.get("type") == "function_call"
    ]
    return ToolTurn(
        calls=calls,
        text=record["text"],
        history_items=record["steps"],
        input_tokens=record["input_tokens"],
        output_tokens=record["output_tokens"],
        cached=cached,
    )

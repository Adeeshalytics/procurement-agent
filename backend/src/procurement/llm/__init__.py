from procurement.config import Settings, get_settings
from procurement.llm.base import LLMClient, LLMError, Usage

__all__ = ["LLMClient", "LLMError", "Usage", "get_llm"]


def get_llm(settings: Settings | None = None) -> LLMClient:
    settings = settings or get_settings()
    if settings.llm_provider == "fake":
        from procurement.llm.fake import FakeLLM

        return FakeLLM(dims=settings.embedding_dims)
    from procurement.llm.gemini import GeminiClient

    return GeminiClient(settings)

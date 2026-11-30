"""Provider routing with fallback and per-call audit (tokens, latency, prompt version)."""

import logging
import uuid
from collections.abc import Awaitable, Callable
from functools import lru_cache

from app.core.config import get_settings
from app.services.llm.base import LLMError, LLMProvider, LLMResult, T
from app.services.llm.prompts import PromptSpec

log = logging.getLogger(__name__)

CallRecorder = Callable[[dict], Awaitable[None]]


class LLMRouter:
    def __init__(self, providers: list[LLMProvider]) -> None:
        if not providers:
            raise ValueError("At least one LLM provider is required")
        self._providers = providers

    async def run(
        self,
        prompt: PromptSpec,
        schema: type[T],
        *,
        job_id: uuid.UUID | None = None,
        record: CallRecorder | None = None,
        **values: str,
    ) -> T:
        system, user = prompt.render(**values)
        last_error: LLMError | None = None
        for provider in self._providers:
            try:
                result: LLMResult[T] = await provider.generate_structured(
                    system=system, user=user, schema=schema
                )
            except LLMError as exc:
                last_error = exc
                log.warning(
                    "LLM call failed; trying next provider",
                    extra={"provider": provider.name, "prompt": prompt.name, "job_id": str(job_id)},
                )
                if record:
                    await record(
                        {
                            "job_id": job_id,
                            "provider": provider.name,
                            "model": "-",
                            "prompt_name": prompt.name,
                            "prompt_version": prompt.version,
                            "success": False,
                            "error": str(exc)[:2000],
                        }
                    )
                continue
            if record:
                await record(
                    {
                        "job_id": job_id,
                        "provider": result.provider,
                        "model": result.model,
                        "prompt_name": prompt.name,
                        "prompt_version": prompt.version,
                        "input_tokens": result.input_tokens,
                        "output_tokens": result.output_tokens,
                        "latency_ms": result.latency_ms,
                        "success": True,
                    }
                )
            return result.parsed
        assert last_error is not None
        raise last_error


def _build_provider(name: str) -> LLMProvider:
    s = get_settings()
    if name == "gemini":
        from app.services.llm.gemini import GeminiProvider

        return GeminiProvider(
            model=s.gemini_model,
            max_tokens=s.gemini_max_tokens,
            api_key=s.gemini_api_key.get_secret_value() if s.gemini_api_key else None,
            rpm=s.gemini_rpm,
            max_retries=s.gemini_max_retries,
        )
    if name == "claude":
        from app.services.llm.claude import ClaudeProvider

        key = s.anthropic_api_key.get_secret_value() if s.anthropic_api_key else None
        return ClaudeProvider(model=s.anthropic_model, max_tokens=s.anthropic_max_tokens, api_key=key)
    if name == "azure_openai":
        from app.services.llm.azure_openai import AzureOpenAIProvider

        return AzureOpenAIProvider(
            endpoint=s.azure_openai_endpoint,
            deployment=s.azure_openai_deployment,
            api_version=s.azure_openai_api_version,
            api_key=s.azure_openai_api_key,
            max_tokens=s.azure_openai_max_tokens,
        )
    raise ValueError(f"Unknown LLM provider {name}")


@lru_cache
def get_llm_router() -> LLMRouter:
    s = get_settings()
    providers = [_build_provider(s.llm_primary)]
    if s.llm_fallback != "none" and s.llm_fallback != s.llm_primary:
        providers.append(_build_provider(s.llm_fallback))
    return LLMRouter(providers)

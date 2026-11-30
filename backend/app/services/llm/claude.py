"""Claude via the official Anthropic SDK, using structured outputs (messages.parse + Pydantic)."""

import time

import anthropic
import pydantic

from app.services.llm.base import LLMError, LLMRefusalError, LLMResult, T


class ClaudeProvider:
    name = "claude"

    def __init__(self, model: str, max_tokens: int, api_key: str | None = None) -> None:
        # api_key from settings (env or backend/.env; Key Vault reference in Azure). When None, the SDK resolves
        # credentials itself (ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN / profile). SDK retries 408/409/429/5xx.
        self._client = anthropic.AsyncAnthropic(api_key=api_key or None, max_retries=3, timeout=300.0)
        self._model = model
        self._max_tokens = max_tokens

    async def generate_structured(self, *, system: str, user: str, schema: type[T]) -> LLMResult[T]:
        started = time.perf_counter()
        try:
            response = await self._client.messages.parse(
                model=self._model,
                max_tokens=self._max_tokens,
                system=system,
                messages=[{"role": "user", "content": user}],
                output_format=schema,
            )
        except anthropic.RateLimitError as exc:
            raise LLMError(f"Claude rate limited: {exc.message}", retryable=True) from exc
        except anthropic.BadRequestError as exc:
            raise LLMError(f"Claude rejected request: {exc.message}") from exc
        except anthropic.APIStatusError as exc:
            raise LLMError(
                f"Claude API error {exc.status_code}: {exc.message}", retryable=exc.status_code >= 500
            ) from exc
        except anthropic.APIConnectionError as exc:
            raise LLMError("Claude connection error", retryable=True) from exc
        except pydantic.ValidationError as exc:
            raise LLMError(f"Claude output failed schema validation: {exc.error_count()} errors") from exc
        except TypeError as exc:
            if "authentication method" in str(exc):
                raise LLMError(
                    "Anthropic API key is not configured: set ANTHROPIC_API_KEY in backend/.env"
                ) from exc
            raise

        if response.stop_reason == "refusal":
            details = getattr(response, "stop_details", None)
            category = details.category if details else None
            raise LLMRefusalError(f"Claude declined the request (category={category})")
        if response.stop_reason == "max_tokens":
            raise LLMError("Claude output truncated at max_tokens; reduce chunk size")
        parsed = response.parsed_output
        if parsed is None:
            raise LLMError("Claude returned no structured output")

        return LLMResult(
            parsed=parsed,
            provider=self.name,
            model=response.model,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )

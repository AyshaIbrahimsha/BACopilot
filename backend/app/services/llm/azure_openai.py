"""Azure OpenAI (GPT) with JSON-schema response format. Auth: API key, or Managed Identity when no key is set."""

import time

import openai
import pydantic

from app.services.llm.base import LLMError, LLMRefusalError, LLMResult, T


class AzureOpenAIProvider:
    name = "azure_openai"

    def __init__(
        self, endpoint: str, deployment: str, api_version: str, api_key: str, max_tokens: int
    ) -> None:
        if api_key:
            self._client = openai.AsyncAzureOpenAI(
                azure_endpoint=endpoint, api_version=api_version, api_key=api_key, max_retries=3
            )
        else:
            from azure.identity.aio import DefaultAzureCredential, get_bearer_token_provider

            token_provider = get_bearer_token_provider(
                DefaultAzureCredential(), "https://cognitiveservices.azure.com/.default"
            )
            self._client = openai.AsyncAzureOpenAI(
                azure_endpoint=endpoint,
                api_version=api_version,
                azure_ad_token_provider=token_provider,
                max_retries=3,
            )
        self._deployment = deployment
        self._max_tokens = max_tokens

    async def generate_structured(self, *, system: str, user: str, schema: type[T]) -> LLMResult[T]:
        started = time.perf_counter()
        try:
            response = await self._client.chat.completions.create(
                model=self._deployment,
                max_completion_tokens=self._max_tokens,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                response_format={
                    "type": "json_schema",
                    "json_schema": {
                        "name": schema.__name__,
                        "schema": schema.model_json_schema(),
                        "strict": False,
                    },
                },
            )
        except openai.RateLimitError as exc:
            raise LLMError("Azure OpenAI rate limited", retryable=True) from exc
        except openai.APIStatusError as exc:
            raise LLMError(f"Azure OpenAI error {exc.status_code}", retryable=exc.status_code >= 500) from exc
        except openai.APIConnectionError as exc:
            raise LLMError("Azure OpenAI connection error", retryable=True) from exc

        choice = response.choices[0]
        if choice.finish_reason == "content_filter" or getattr(choice.message, "refusal", None):
            raise LLMRefusalError("Azure OpenAI content filter / refusal")
        if choice.finish_reason == "length":
            raise LLMError("Azure OpenAI output truncated; reduce chunk size")
        try:
            parsed = schema.model_validate_json(choice.message.content or "")
        except pydantic.ValidationError as exc:
            raise LLMError(
                f"Azure OpenAI output failed schema validation: {exc.error_count()} errors"
            ) from exc

        usage = response.usage
        return LLMResult(
            parsed=parsed,
            provider=self.name,
            model=response.model,
            input_tokens=usage.prompt_tokens if usage else 0,
            output_tokens=usage.completion_tokens if usage else 0,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )

"""Google Gemini via the official google-genai SDK (default model: gemini-3.5-flash-lite, free tier).

Free-tier specifics handled here:
- a client-side requests-per-minute throttle, so concurrent jobs don't burst into 429s;
- retries on 429 / 5xx honouring the server's RetryInfo delay;
- daily-quota exhaustion is reported immediately instead of being retried for minutes.
"""

import asyncio
import copy
import random
import re
import time
from typing import Any

import pydantic
from google import genai
from google.genai import errors, types

from app.services.llm.base import LLMError, LLMRefusalError, LLMResult, T

BLOCKED_FINISH_REASONS = {
    getattr(types.FinishReason, name)
    for name in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "RECITATION", "SPII", "MODEL_ARMOR")
    if hasattr(types.FinishReason, name)
}
MAX_BACKOFF_SECONDS = 60.0
_RETRY_DELAY = re.compile(r"'retryDelay':\s*'(\d+(?:\.\d+)?)s'|\"retryDelay\":\s*\"(\d+(?:\.\d+)?)s\"")


def inline_refs(schema: dict[str, Any]) -> dict[str, Any]:
    """Resolve Pydantic's $defs/$ref into one self-contained JSON schema (no recursive models are used)."""
    defs = schema.get("$defs", {})

    def resolve(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                name = node["$ref"].rsplit("/", 1)[-1]
                return resolve(copy.deepcopy(defs[name]))
            return {k: resolve(v) for k, v in node.items() if k != "$defs"}
        if isinstance(node, list):
            return [resolve(v) for v in node]
        return node

    return resolve(schema)


class _RateLimiter:
    """Spaces calls at 60/rpm seconds across all concurrent jobs in this process."""

    def __init__(self, rpm: int) -> None:
        self._interval = 60.0 / rpm if rpm > 0 else 0.0
        self._lock = asyncio.Lock()
        self._next = 0.0

    async def wait(self) -> None:
        if not self._interval:
            return
        async with self._lock:
            now = time.monotonic()
            if self._next > now:
                await asyncio.sleep(self._next - now)
            self._next = max(now, self._next) + self._interval


class GeminiProvider:
    name = "gemini"

    def __init__(
        self,
        model: str,
        max_tokens: int,
        api_key: str | None = None,
        rpm: int = 10,
        max_retries: int = 5,
        client: Any = None,
    ) -> None:
        self._model = model
        self._max_tokens = max_tokens
        self._api_key = api_key or None
        self._client = client  # injectable for tests; created lazily otherwise
        self._limiter = _RateLimiter(rpm)
        self._max_retries = max_retries

    def _get_client(self) -> Any:
        if self._client is None:
            try:
                # With api_key=None the SDK falls back to GEMINI_API_KEY / GOOGLE_API_KEY from the process env.
                self._client = genai.Client(api_key=self._api_key)
            except ValueError as exc:
                raise LLMError(
                    "Gemini API key is not configured: set GEMINI_API_KEY in backend/.env"
                ) from exc
        return self._client

    @staticmethod
    def _retry_delay(exc: errors.APIError, attempt: int) -> float:
        m = _RETRY_DELAY.search(str(exc.details if hasattr(exc, "details") else exc))
        if m:
            return min(MAX_BACKOFF_SECONDS, float(m.group(1) or m.group(2)) + random.uniform(0, 1))  # noqa: S311
        return min(MAX_BACKOFF_SECONDS, 2.0**attempt + random.uniform(0, 1))  # noqa: S311

    async def generate_structured(self, *, system: str, user: str, schema: type[T]) -> LLMResult[T]:
        client = self._get_client()
        config = types.GenerateContentConfig(
            system_instruction=system,
            response_mime_type="application/json",
            response_json_schema=inline_refs(schema.model_json_schema()),
            max_output_tokens=self._max_tokens,
        )
        started = time.perf_counter()
        attempt = 0
        while True:
            await self._limiter.wait()
            retry_after: errors.APIError
            try:
                response = await client.aio.models.generate_content(
                    model=self._model, contents=user, config=config
                )
                break
            except errors.ClientError as exc:
                text = str(exc)
                if exc.code == 429 and "PerDay" in text:
                    raise LLMError(
                        "Gemini free-tier daily quota exhausted; it resets at midnight Pacific"
                    ) from exc
                if exc.code in (401, 403) or (exc.code == 400 and "API key" in text):
                    raise LLMError(f"Gemini rejected the API key ({exc.code})") from exc
                if exc.code != 429 or attempt >= self._max_retries:
                    raise LLMError(
                        f"Gemini API error {exc.code}: {text[:500]}", retryable=exc.code == 429
                    ) from exc
                retry_after = exc
            except errors.ServerError as exc:
                if attempt >= self._max_retries:
                    raise LLMError(f"Gemini server error {exc.code}", retryable=True) from exc
                retry_after = exc
            except errors.APIError as exc:
                raise LLMError(f"Gemini API error {exc.code}") from exc
            attempt += 1
            await asyncio.sleep(self._retry_delay(retry_after, attempt))

        feedback = getattr(response, "prompt_feedback", None)
        if feedback is not None and getattr(feedback, "block_reason", None):
            raise LLMRefusalError(f"Gemini blocked the prompt ({feedback.block_reason})")
        candidates = getattr(response, "candidates", None) or []
        if not candidates:
            raise LLMError("Gemini returned no candidates")
        finish = candidates[0].finish_reason
        if finish in BLOCKED_FINISH_REASONS:
            raise LLMRefusalError(f"Gemini stopped for safety/policy reasons ({finish})")
        if finish == types.FinishReason.MAX_TOKENS:
            raise LLMError("Gemini output truncated at max_output_tokens; reduce chunk size")

        try:
            parsed = schema.model_validate_json(response.text or "")
        except pydantic.ValidationError as exc:
            raise LLMError(f"Gemini output failed schema validation: {exc.error_count()} errors") from exc

        usage = getattr(response, "usage_metadata", None)
        output_tokens = 0
        if usage is not None:
            output_tokens = (usage.candidates_token_count or 0) + (
                getattr(usage, "thoughts_token_count", 0) or 0
            )
        return LLMResult(
            parsed=parsed,
            provider=self.name,
            model=getattr(response, "model_version", None) or self._model,
            input_tokens=(usage.prompt_token_count or 0) if usage is not None else 0,
            output_tokens=output_tokens,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )

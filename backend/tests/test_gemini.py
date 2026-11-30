"""GeminiProvider against a fake google-genai client: parsing, retries, quota, safety, truncation, schema."""

import json
from types import SimpleNamespace
from typing import Any

import pytest
from google.genai import errors, types

from app.core.config import Settings
from app.services.llm import gemini as gemini_module
from app.services.llm.base import LLMError, LLMRefusalError
from app.services.llm.gemini import GeminiProvider, inline_refs
from app.services.llm.schemas import ReviewResult, StoryGenerationResult

STORY_JSON = {
    "stories": [
        {
            "title": "Upload invoices",
            "persona": "Corporate Banking Maker",
            "goal": "to upload invoices",
            "benefit": "I can request financing",
            "description": "",
            "business_value": "Faster funding",
            "story_points": 3,
            "priority": "high",
            "acceptance_criteria": [
                {"category": "boundary", "given": "a 20.1MB PDF", "when": "I upload", "then": "size error"}
            ],
            "definition_of_done": ["Code reviewed"],
        }
    ]
}


def _response(payload: Any, finish: types.FinishReason = types.FinishReason.STOP) -> SimpleNamespace:
    return SimpleNamespace(
        text=json.dumps(payload),
        candidates=[SimpleNamespace(finish_reason=finish)],
        prompt_feedback=None,
        usage_metadata=SimpleNamespace(
            prompt_token_count=120, candidates_token_count=40, thoughts_token_count=10
        ),
        model_version="gemini-3.5-flash-lite",
    )


def _rate_limited(per_day: bool = False) -> errors.ClientError:
    quota = "GenerateRequestsPerDayPerProjectPerModel-FreeTier" if per_day else "GenerateRequestsPerMinute"
    body = {
        "error": {
            "code": 429,
            "message": "Resource has been exhausted",
            "status": "RESOURCE_EXHAUSTED",
            "details": [
                {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [{"quotaId": quota}]},
                {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "0s"},
            ],
        }
    }
    return errors.ClientError(429, body)


class FakeModels:
    def __init__(self, outcomes: list[Any]) -> None:
        self.outcomes = outcomes
        self.calls: list[dict[str, Any]] = []

    async def generate_content(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _provider(outcomes: list[Any], max_retries: int = 3) -> tuple[GeminiProvider, FakeModels]:
    models = FakeModels(outcomes)
    client = SimpleNamespace(aio=SimpleNamespace(models=models))
    provider = GeminiProvider(
        model="gemini-3.5-flash-lite", max_tokens=1000, rpm=0, max_retries=max_retries, client=client
    )
    return provider, models


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    async def instant(_: float) -> None:
        return None

    monkeypatch.setattr(gemini_module.asyncio, "sleep", instant)


async def test_parses_structured_output_and_usage() -> None:
    provider, models = _provider([_response(STORY_JSON)])
    result = await provider.generate_structured(system="sys", user="usr", schema=StoryGenerationResult)
    assert result.parsed.stories[0].acceptance_criteria[0].category == "boundary"
    assert (result.input_tokens, result.output_tokens) == (120, 50)
    config = models.calls[0]["config"]
    assert config.system_instruction == "sys" and config.response_mime_type == "application/json"
    assert "$ref" not in json.dumps(config.response_json_schema)


async def test_retries_per_minute_rate_limit_then_succeeds() -> None:
    provider, models = _provider([_rate_limited(), _rate_limited(), _response(STORY_JSON)])
    result = await provider.generate_structured(system="s", user="u", schema=StoryGenerationResult)
    assert len(models.calls) == 3 and result.parsed.stories


async def test_daily_quota_is_not_retried() -> None:
    provider, models = _provider([_rate_limited(per_day=True), _response(STORY_JSON)])
    with pytest.raises(LLMError, match="daily quota"):
        await provider.generate_structured(system="s", user="u", schema=StoryGenerationResult)
    assert len(models.calls) == 1


async def test_gives_up_after_max_retries() -> None:
    provider, models = _provider([_rate_limited()] * 3, max_retries=2)
    with pytest.raises(LLMError):
        await provider.generate_structured(system="s", user="u", schema=StoryGenerationResult)
    assert len(models.calls) == 3


async def test_safety_stop_is_a_refusal() -> None:
    provider, _ = _provider([_response({}, finish=types.FinishReason.SAFETY)])
    with pytest.raises(LLMRefusalError):
        await provider.generate_structured(system="s", user="u", schema=StoryGenerationResult)


async def test_truncation_and_bad_json_are_errors() -> None:
    provider, _ = _provider([_response(STORY_JSON, finish=types.FinishReason.MAX_TOKENS)])
    with pytest.raises(LLMError, match="truncated"):
        await provider.generate_structured(system="s", user="u", schema=StoryGenerationResult)
    provider, _ = _provider([_response({"stories": [{"title": 1}]})])
    with pytest.raises(LLMError, match="schema validation"):
        await provider.generate_structured(system="s", user="u", schema=StoryGenerationResult)


async def test_missing_key_gives_actionable_error(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    provider = GeminiProvider(model="gemini-3.5-flash-lite", max_tokens=100, rpm=0)
    with pytest.raises(LLMError, match="GEMINI_API_KEY"):
        await provider.generate_structured(system="s", user="u", schema=StoryGenerationResult)


def test_inline_refs_resolves_nested_models() -> None:
    schema = inline_refs(ReviewResult.model_json_schema())
    item = schema["properties"]["reviews"]["items"]
    assert "$defs" not in schema
    assert item["properties"]["invest"]["properties"]["testable"]["type"] == "integer"


def test_gemini_is_default_provider_and_key_read_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BAC_LLM_PRIMARY", raising=False)
    monkeypatch.setenv("GOOGLE_API_KEY", "AIza-test")
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.llm_primary == "gemini" and settings.llm_fallback == "none"
    assert settings.gemini_api_key is not None and settings.gemini_api_key.get_secret_value() == "AIza-test"

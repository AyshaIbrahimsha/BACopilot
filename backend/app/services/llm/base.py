from dataclasses import dataclass
from typing import Protocol, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


class LLMError(Exception):
    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


class LLMRefusalError(LLMError):
    """The model declined (safety classifier / content filter). Router tries the fallback provider."""


@dataclass
class LLMResult[R: BaseModel]:
    parsed: R
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    latency_ms: int


class LLMProvider(Protocol):
    name: str

    async def generate_structured(self, *, system: str, user: str, schema: type[T]) -> LLMResult[T]:
        """Return a schema-validated object or raise LLMError / LLMRefusalError."""
        ...

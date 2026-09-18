from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from .contracts import ReviewRecord
from .files import read_jsonl


class ProviderError(RuntimeError):
    """Non-retriable provider failure."""


class ProviderTemporaryError(ProviderError):
    """Retriable provider failure such as rate limiting or transient unavailability."""


class ProviderOutputError(ProviderTemporaryError):
    """Retriable malformed or contract-incomplete model output."""


class ProviderJsonSyntaxError(ProviderOutputError):
    """Retriable model JSON syntax failure retaining the raw response."""

    def __init__(self, message: str, *, raw_text: str = "") -> None:
        super().__init__(message)
        self.raw_text = raw_text


class ProviderTruncatedOutputError(ProviderTemporaryError):
    """Retriable output that appears incomplete or truncated."""


class ProviderProtocolError(ProviderError):
    """Non-retriable response that violates the requested output contract."""

    def __init__(self, message: str, *, raw_response: Any | None = None) -> None:
        super().__init__(message)
        self.raw_response = raw_response


class ReviewProvider(ABC):
    name: str

    @abstractmethod
    def load_reviews(self) -> list[ReviewRecord]:
        raise NotImplementedError


class ExistingCacheProvider(ReviewProvider):
    name = "existing_cache"

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def load_reviews(self) -> list[ReviewRecord]:
        if not self.path.is_file():
            raise ProviderError(f"review cache not found: {self.path}")
        reviews: list[ReviewRecord] = []
        for row in read_jsonl(self.path):
            try:
                reviews.append(ReviewRecord(**row))
            except TypeError as exc:
                raise ProviderError(f"review cache schema mismatch: {self.path.name}") from exc
        return reviews


class LLMProvider(ABC):
    model_id: str
    model_version: str

    @abstractmethod
    def extract_batch(
        self, batch_id: str, reviews: list[ReviewRecord], *, timeout_seconds: float
    ) -> dict[str, Any]:
        raise NotImplementedError


class SearchIntelligenceProvider(ABC):
    name: str

    @abstractmethod
    def fetch_for_asins(self, asins: list[str]) -> dict[str, Any]:
        raise NotImplementedError


class FakeLLMProvider(LLMProvider):
    """Deterministic test provider. Its output is never a semantic analysis result."""

    model_id = "fake-no-llm"
    model_version = "fake-v1"

    def __init__(
        self,
        *,
        temporary_failures: dict[str, int] | None = None,
        permanent_failures: set[str] | None = None,
    ) -> None:
        self.temporary_failures = dict(temporary_failures or {})
        self.permanent_failures = set(permanent_failures or set())
        self.call_counts: dict[str, int] = {}

    def extract_batch(
        self, batch_id: str, reviews: list[ReviewRecord], *, timeout_seconds: float
    ) -> dict[str, Any]:
        del timeout_seconds
        attempt = self.call_counts.get(batch_id, 0) + 1
        self.call_counts[batch_id] = attempt
        if batch_id in self.permanent_failures:
            raise ProviderError(f"fake permanent failure: {batch_id}")
        if attempt <= self.temporary_failures.get(batch_id, 0):
            raise ProviderTemporaryError(f"fake temporary failure: {batch_id}")
        return {
            "batch_id": batch_id,
            "provider": self.model_id,
            "semantic_analysis": False,
            "reviews": [
                {
                    "asin": review.asin,
                    "content_hash": review.content_hash,
                    "items": [],
                    "status": "fake_validated",
                }
                for review in reviews
            ],
        }

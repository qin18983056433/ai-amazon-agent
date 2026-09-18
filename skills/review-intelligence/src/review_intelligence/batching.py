from __future__ import annotations

import math

from .contracts import BatchPlan, ReviewRecord


def estimate_tokens(text: str) -> int:
    # Conservative language-agnostic estimate until the internal tokenizer is available.
    return max(1, math.ceil(len(text.encode("utf-8")) / 3))


def dataset_tier(count: int) -> str:
    if count <= 200:
        return "T0"
    if count <= 500:
        return "T1"
    if count <= 1000:
        return "T2"
    if count <= 3000:
        return "T3"
    return "T4"


def build_batches(
    reviews: list[ReviewRecord], *, max_batch_tokens: int, max_reviews_per_batch: int
) -> list[BatchPlan]:
    if max_batch_tokens < 1 or max_reviews_per_batch < 1:
        raise ValueError("batch limits must be positive")
    plans: list[BatchPlan] = []
    current: list[ReviewRecord] = []
    current_tokens = 0

    def flush() -> None:
        nonlocal current, current_tokens
        if not current:
            return
        index = len(plans) + 1
        plans.append(
            BatchPlan(
                batch_id=f"{current[0].asin}-batch-{index:05d}",
                asin=current[0].asin,
                review_hashes=[item.content_hash for item in current],
                review_count=len(current),
                estimated_input_tokens=current_tokens,
            )
        )
        current = []
        current_tokens = 0

    # Stable hash ordering behaves like a deterministic shuffle while keeping
    # ASINs isolated, so reruns preserve batch boundaries and checkpoints.
    for review in sorted(reviews, key=lambda item: (item.asin, item.content_hash)):
        tokens = estimate_tokens(review.review_content) + 24
        would_overflow = current and (
            len(current) >= max_reviews_per_batch
            or current_tokens + tokens > max_batch_tokens
            or current[0].asin != review.asin
        )
        if would_overflow:
            flush()
        current.append(review)
        current_tokens += tokens
        if tokens > max_batch_tokens:
            flush()
    flush()
    return plans

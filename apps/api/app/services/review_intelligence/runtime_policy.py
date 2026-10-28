from __future__ import annotations

from typing import Protocol


class RuntimeOptions(Protocol):
    model_choice: str
    dynamic_scheduling: bool
    max_reviews_per_batch: int
    concurrency: int


def queue_lane(options: RuntimeOptions) -> str:
    """Map one model account to its scheduler capacity lane."""
    if options.model_choice.startswith("deepseek_"):
        return "deepseek"
    return "cloud" if options.model_choice in {"gpt_5_6_sol", "gpt_6_1_sol"} else "local"


def runtime_scheduling(options: RuntimeOptions) -> tuple[int, int]:
    """Return bounded batch/concurrency settings without mutating options."""
    if not options.dynamic_scheduling:
        return options.max_reviews_per_batch, options.concurrency
    if options.model_choice in {"deepseek_v4_1_flash", "deepseek_v4_flash"}:
        return min(options.max_reviews_per_batch, 50), min(options.concurrency, 4)
    if options.model_choice == "deepseek_v4_pro":
        return min(options.max_reviews_per_batch, 40), min(options.concurrency, 4)
    if options.model_choice in {"gpt_5_6_sol", "gpt_6_1_sol"}:
        return min(options.max_reviews_per_batch, 20), min(options.concurrency, 4)
    # The local 27B model is memory-bound. Two streams retain useful
    # throughput without multiplying long-context KV-cache pressure.
    return min(options.max_reviews_per_batch, 15), min(options.concurrency, 2)

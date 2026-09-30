from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(slots=True)
class ReviewRecord:
    asin: str
    source: str
    source_review_id: str | None
    marketplace: str | None
    variant_label: str | None
    rating: int | None
    review_title: str | None
    review_content: str
    review_date: str | None
    verified_purchase: bool | None
    helpful_votes: int | None
    content_hash: str
    low_information: bool
    source_file: str
    source_row: int
    media_type: str = "text"
    image_urls: str = ""
    video_urls: str = ""
    image_count: int = 0
    video_count: int = 0
    # 市场细分归属用：子体评论文件里记录它来自哪个父体（细分条件按父体给出）。
    parent_asin: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class BatchPlan:
    batch_id: str
    asin: str
    review_hashes: list[str]
    review_count: int
    estimated_input_tokens: int
    status: str = "pending"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

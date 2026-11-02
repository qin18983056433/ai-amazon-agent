from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .contracts import ReviewRecord


_ASIN_RE = re.compile(r"\b([A-Z0-9]{10})\b", re.IGNORECASE)


def normalize_text(value: Any) -> str:
    if value is None:
        return ""
    text = unicodedata.normalize("NFC", str(value))
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return "\n".join(line.strip() for line in text.strip().split("\n"))


def content_hash(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def infer_asin(path: str | Path) -> str | None:
    match = _ASIN_RE.search(Path(path).name)
    return match.group(1).upper() if match else None


def _pick(row: dict[str, Any], *names: str) -> Any:
    for name in names:
        value = row.get(name)
        if value is not None and str(value).strip() != "":
            return value
    return None


def _to_int(value: Any) -> int | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        return int(float(str(value).strip()))
    except ValueError:
        return None


def _to_bool(value: Any) -> bool | None:
    if value is None or str(value).strip() == "":
        return None
    token = str(value).strip().lower()
    if token in {"y", "yes", "true", "1", "是", "vp"}:
        return True
    if token in {"n", "no", "false", "0", "否"}:
        return False
    return None


def _media_type(row: dict[str, Any]) -> str:
    explicit = normalize_text(_pick(row, "media_type", "媒体类型")).lower()
    if explicit in {"video", "image", "text"}:
        return explicit
    if _to_bool(_pick(row, "has_video", "视频", "包含视频")):
        return "video"
    if _to_bool(_pick(row, "has_image", "图片", "包含图片")):
        return "image"
    return "text"


def _media_count(value: Any, raw: str) -> int:
    parsed = _to_int(value)
    if parsed is not None:
        return max(0, parsed)
    if not raw:
        return 0
    try:
        payload = json.loads(raw)
        return len(payload) if isinstance(payload, list) else 1
    except (json.JSONDecodeError, TypeError):
        return 1


def row_to_review(
    row: dict[str, Any], *, asin: str, source_file: str, source_row: int
) -> ReviewRecord | None:
    content = normalize_text(_pick(row, "内容", "review_content", "content", "评论内容"))
    if not content:
        return None
    source = normalize_text(_pick(row, "source", "来源")) or "file"
    review_id = normalize_text(_pick(row, "review_id", "source_review_id", "评论ID")) or None
    rating = _to_int(_pick(row, "星级", "rating", "star", "stars"))
    if rating is not None and not 1 <= rating <= 5:
        rating = None
    image_urls = normalize_text(_pick(row, "图片链接", "image_urls", "images"))
    video_urls = normalize_text(_pick(row, "视频链接", "video_urls", "videos"))
    return ReviewRecord(
        asin=asin.upper(),
        source=source,
        source_review_id=review_id,
        marketplace=normalize_text(_pick(row, "所属国家", "marketplace", "市场")) or None,
        variant_label=normalize_text(_pick(row, "型号", "variant_label", "variant")) or None,
        rating=rating,
        review_title=normalize_text(_pick(row, "标题", "review_title", "title")) or None,
        review_content=content,
        review_date=normalize_text(_pick(row, "评论时间", "review_date", "date")) or None,
        verified_purchase=_to_bool(_pick(row, "VP评论", "verified_purchase", "verified")),
        helpful_votes=_to_int(_pick(row, "赞同数", "helpful_votes", "helpful")),
        content_hash=content_hash(content),
        low_information=len(content) <= 20,
        source_file=Path(source_file).name,
        source_row=source_row,
        media_type=_media_type(row),
        image_urls=image_urls,
        video_urls=video_urls,
        image_count=_media_count(_pick(row, "图片数量", "image_count"), image_urls),
        video_count=_media_count(_pick(row, "视频数量", "video_count"), video_urls),
        parent_asin=(
            normalize_text(_pick(row, "父体ASIN", "父ASIN", "parent_asin", "parent")).upper() or None
        ),
    )


def deduplicate(reviews: list[ReviewRecord]) -> tuple[list[ReviewRecord], list[dict[str, Any]]]:
    kept: list[ReviewRecord] = []
    duplicates: list[dict[str, str]] = []
    seen: set[tuple[str, ...]] = set()
    for review in reviews:
        if review.source_review_id:
            key = ("id", (review.asin or "").upper(), review.source, review.source_review_id)
            reason = "source_review_id"
        else:
            # 父 ASIN池和子 ASIN池可能没有评论 ID。去重必须保留 ASIN
            # 维度：同一评论文本可能因为亚马逊共享评论池出现在多个
            # ASIN 下，不能把它们合并成首个 ASIN（否则细分市场会只剩
            # 一个 ASIN）。同一 ASIN 内才按内容指纹去重。
            # 只按「ASIN + 正文」判重：同一条评论被重复抓到时日期/星级/标题
            # 会有细微差异，带进指纹会把同一条评论算成多条（实测 1505 行只有
            # 1071 条不同正文）。跨 ASIN 仍各自保留，不合并不同产品。
            key = (
                "fingerprint",
                (review.asin or "").upper(),
                review.source,
                review.content_hash,
            )
            reason = "content_fingerprint"
        if key in seen:
            duplicates.append({
                "asin": review.asin,
                "content_hash": review.content_hash,
                "source_file": review.source_file,
                "source_row": review.source_row,
                "reason": reason,
            })
            continue
        seen.add(key)
        kept.append(review)
    return kept, duplicates


TIME_WINDOW_DAYS = {
    "30d": 30,
    "3m": 90,
    "6m": 180,
    "12m": 365,
    "18m": 548,
    "24m": 730,
    "36m": 1095,
}


def _parse_review_date(value: str | None) -> date | None:
    token = normalize_text(value)
    if not token:
        return None
    try:
        return datetime.fromisoformat(token.replace("Z", "+00:00")).date()
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%m/%d/%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(token[:10], fmt).date()
        except ValueError:
            continue
    return None


def filter_reviews_by_time(
    reviews: list[ReviewRecord], *, window: str = "12m",
    start_date: str | None = None, end_date: str | None = None,
    include_missing_dates: bool = True, as_of: date | None = None,
) -> tuple[list[ReviewRecord], dict[str, int | str | None]]:
    window = window.lower()
    if window not in {"all", "custom", *TIME_WINDOW_DAYS}:
        raise ValueError(f"unsupported time window: {window}")
    end = _parse_review_date(end_date) or as_of or datetime.now(timezone.utc).date()
    if window == "custom":
        start = _parse_review_date(start_date)
        if start is None:
            raise ValueError("custom time window requires start_date")
    elif window == "all":
        start = None
    else:
        start = end - timedelta(days=TIME_WINDOW_DAYS[window] - 1)
    if start and start > end:
        raise ValueError("start_date must not be after end_date")
    kept, missing, out_of_range = [], 0, 0
    for review in reviews:
        value = _parse_review_date(review.review_date)
        if value is None:
            missing += 1
            if include_missing_dates:
                kept.append(review)
        elif (start is None or value >= start) and value <= end:
            kept.append(review)
        else:
            out_of_range += 1
    return kept, {
        "window": window, "start_date": start.isoformat() if start else None,
        "end_date": end.isoformat(), "include_missing_dates": include_missing_dates,
        "missing_date_reviews": missing, "out_of_range_reviews": out_of_range,
    }

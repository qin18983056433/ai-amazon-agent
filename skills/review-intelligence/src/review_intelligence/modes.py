from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from .contracts import ReviewRecord
from .files import read_jsonl


MODES = {"FULL", "FAST", "INCREMENTAL"}


@dataclass(frozen=True, slots=True)
class AnalysisIdentity:
    schema_version: str
    prompt_version: str
    model_id: str
    model_version: str
    taxonomy_version: str


@dataclass(slots=True)
class SelectionResult:
    selected: list[ReviewRecord]
    reasons: dict[tuple[str, str], str]
    analysis_keys: dict[tuple[str, str], str]
    cached_reused: int = 0


def analysis_key(review: ReviewRecord, identity: AnalysisIdentity) -> str:
    payload = {
        "content_hash": review.content_hash,
        "schema_version": identity.schema_version,
        "prompt_version": identity.prompt_version,
        "model_id": identity.model_id,
        "model_version": identity.model_version,
        "taxonomy_version": identity.taxonomy_version,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _length_tier(review: ReviewRecord) -> str:
    size = len(review.review_content)
    return "short" if size <= 50 else "medium" if size <= 250 else "long"


def _time_bucket(review: ReviewRecord) -> str:
    value = review.review_date or ""
    return value[:7] if len(value) >= 7 else "unknown"


def _stratum(review: ReviewRecord) -> tuple:
    return (
        review.rating if review.rating is not None else "unknown",
        _time_bucket(review),
        review.verified_purchase if review.verified_purchase is not None else "unknown",
        _length_tier(review),
        review.media_type,
    )


def _fast_select(reviews: list[ReviewRecord], target: int) -> list[ReviewRecord]:
    if target >= len(reviews):
        return list(reviews)
    groups: dict[tuple, list[ReviewRecord]] = defaultdict(list)
    for review in reviews:
        groups[_stratum(review)].append(review)
    for rows in groups.values():
        rows.sort(key=lambda item: item.content_hash)
    ordered_groups = sorted(groups.items(), key=lambda item: (-len(item[1]), repr(item[0])))
    selected: list[ReviewRecord] = []
    cursor = 0
    while len(selected) < target:
        progressed = False
        for _, rows in ordered_groups:
            if cursor < len(rows):
                selected.append(rows[cursor])
                progressed = True
                if len(selected) >= target:
                    break
        if not progressed:
            break
        cursor += 1
    return selected


def select_reviews(
    reviews: list[ReviewRecord],
    *,
    mode: str,
    identity: AnalysisIdentity,
    fast_max_reviews_per_asin: int = 200,
    analysis_index_path: str | Path | None = None,
) -> SelectionResult:
    normalized_mode = mode.upper()
    if normalized_mode not in MODES:
        raise ValueError(f"unsupported analysis mode: {mode}")
    if fast_max_reviews_per_asin < 1:
        raise ValueError("fast_max_reviews_per_asin must be positive")
    keys = {(review.asin, review.content_hash): analysis_key(review, identity) for review in reviews}
    reasons: dict[tuple[str, str], str] = {}

    if normalized_mode == "FULL":
        for review in reviews:
            reasons[(review.asin, review.content_hash)] = "full_all_valid_reviews"
        return SelectionResult(list(reviews), reasons, keys)

    if normalized_mode == "FAST":
        by_asin: dict[str, list[ReviewRecord]] = defaultdict(list)
        for review in reviews:
            by_asin[review.asin].append(review)
        selected: list[ReviewRecord] = []
        for asin in sorted(by_asin):
            rows = _fast_select(by_asin[asin], min(fast_max_reviews_per_asin, len(by_asin[asin])))
            selected.extend(rows)
            for review in rows:
                reasons[(review.asin, review.content_hash)] = "fast_stratified"
        selected_keys = {(review.asin, review.content_hash) for review in selected}
        for review in reviews:
            key = (review.asin, review.content_hash)
            if key not in selected_keys:
                reasons[key] = "fast_not_selected"
        return SelectionResult(selected, reasons, keys)

    if "unconfigured" in {
        identity.prompt_version,
        identity.model_id,
        identity.model_version,
        identity.taxonomy_version,
    }:
        raise ValueError("INCREMENTAL requires configured model, prompt and taxonomy versions")
    completed_keys: set[str] = set()
    if analysis_index_path is not None:
        index_path = Path(analysis_index_path)
        if not index_path.is_file():
            raise ValueError(f"analysis index not found: {index_path}")
        completed_keys = {
            str(row.get("analysis_key"))
            for row in read_jsonl(index_path)
            if row.get("status") == "completed" and row.get("analysis_key")
        }
    selected = []
    reused = 0
    for review in reviews:
        key = keys[(review.asin, review.content_hash)]
        if key in completed_keys:
            reused += 1
            reasons[(review.asin, review.content_hash)] = "incremental_cached_reuse"
            continue
        selected.append(review)
        reasons[(review.asin, review.content_hash)] = "incremental_new_or_invalidated"
    return SelectionResult(selected, reasons, keys, cached_reused=reused)

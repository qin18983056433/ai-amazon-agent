from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .batching import build_batches, dataset_tier
from .contracts import ReviewRecord
from .files import read_csv_rows, read_json, utc_now, write_json, write_jsonl
from .modes import AnalysisIdentity, select_reviews
from .preprocessing import deduplicate, filter_reviews_by_time, infer_asin, row_to_review
from .variant_condition import apply_variant_conditions, load_conditions


SCHEMA_VERSION = "review-file-v1"
PLANNER_VERSION = "token-plan-v1"


def _checksum(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def prepare_run(
    sources: list[tuple[Path, str | None]],
    *,
    workspace: Path,
    max_batch_tokens: int,
    max_reviews_per_batch: int,
    xlsx_reader,
    xlsx_writer,
    analysis_mode: str = "FULL",
    fast_max_reviews_per_asin: int = 200,
    max_reviews_per_asin: int | None = None,
    analysis_index_path: str | Path | None = None,
    analysis_identity: AnalysisIdentity | None = None,
    time_window: str = "12m",
    start_date: str | None = None,
    end_date: str | None = None,
    include_missing_dates: bool = True,
    variant_conditions_path: str | Path | None = None,
) -> dict[str, Any]:
    started = utc_now()
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    run_dir = workspace / "runs" / run_id
    all_reviews: list[ReviewRecord] = []
    invalid_rows: list[dict[str, Any]] = []
    input_meta: list[dict[str, Any]] = []

    for source_path, explicit_asin in sources:
        # A routed child input is named mcp-{child_asin}.csv/rag-{child_asin}.csv.
        # Its filename is the authoritative identity; an inherited parent ASIN
        # passed by the API must not overwrite that child identity.
        inferred_asin = infer_asin(source_path)
        asin = (inferred_asin or explicit_asin or "").upper()
        if not asin:
            raise ValueError(f"ASIN missing and not inferable from filename: {source_path.name}")
        if source_path.suffix.lower() == ".xlsx":
            rows = xlsx_reader(source_path)
        elif source_path.suffix.lower() in {".csv", ".tsv"}:
            rows = read_csv_rows(source_path)
        else:
            raise ValueError(f"unsupported input format: {source_path.suffix}")
        for index, row in enumerate(rows, start=2):
            record = row_to_review(
                row, asin=asin, source_file=str(source_path), source_row=index
            )
            if record is None:
                invalid_rows.append({"file": source_path.name, "row": index, "reason": "empty_content"})
            else:
                all_reviews.append(record)
        input_meta.append(
            {
                "file": source_path.name,
                "asin": asin,
                "sha256": _checksum(source_path),
                "row_count": len(rows),
            }
        )

    time_filtered_reviews, time_filter = filter_reviews_by_time(
        all_reviews, window=time_window, start_date=start_date, end_date=end_date,
        include_missing_dates=include_missing_dates,
    )
    occurrence_counts = Counter((item.asin, item.content_hash) for item in time_filtered_reviews)
    kept, duplicates = deduplicate(time_filtered_reviews)
    kept.sort(key=lambda item: (item.asin, item.source_row, item.content_hash))
    # 市场细分导入时按目标变体条件分流：不匹配 / 待确认的评论仍留在原始评论与处理状态索引，
    # 但不进入语义分析，因此不进五维、15 维和证据等结论性统计。人工输入 ASIN 不传条件文件，
    # 这里完全跳过，行为与历史一致。
    eligible = kept
    condition_summary: dict[str, Any] | None = None
    condition_decisions: dict[str, dict[str, Any]] = {}
    if variant_conditions_path:
        segment_name, condition_targets = load_conditions(variant_conditions_path)
        eligible, condition_decisions, condition_summary = apply_variant_conditions(
            kept, condition_targets, segment=segment_name
        )
    identity = analysis_identity or AnalysisIdentity(
        schema_version=SCHEMA_VERSION,
        prompt_version="unconfigured",
        model_id="unconfigured",
        model_version="unconfigured",
        taxonomy_version="unconfigured",
    )
    selection_pool = eligible
    if max_reviews_per_asin:
        capped: list[ReviewRecord] = []
        pool_by_asin: dict[str, list[ReviewRecord]] = defaultdict(list)
        for review in eligible:
            pool_by_asin[review.asin].append(review)
        for reviews in pool_by_asin.values():
            reviews.sort(key=lambda item: (item.review_date or "", item.source_row), reverse=True)
            capped.extend(reviews[:max_reviews_per_asin])
        selection_pool = capped
    selection = select_reviews(
        selection_pool,
        mode=analysis_mode,
        identity=identity,
        fast_max_reviews_per_asin=fast_max_reviews_per_asin,
        analysis_index_path=analysis_index_path,
    )
    selected_reviews = sorted(
        selection.selected, key=lambda item: (item.asin, item.source_row, item.content_hash)
    )
    by_asin: dict[str, list[ReviewRecord]] = defaultdict(list)
    for review in kept:
        by_asin[review.asin].append(review)

    selected_by_asin: dict[str, list[ReviewRecord]] = defaultdict(list)
    for review in selected_reviews:
        selected_by_asin[review.asin].append(review)
    batches = []
    for asin_reviews in selected_by_asin.values():
        batches.extend(
            build_batches(
                asin_reviews,
                max_batch_tokens=max_batch_tokens,
                max_reviews_per_batch=max_reviews_per_batch,
            )
        )

    selected_keys = {(review.asin, review.content_hash) for review in selected_reviews}
    time_filtered_sources = {(review.source_file, review.source_row) for review in time_filtered_reviews}
    duplicate_sources = {(row["source_file"], row["source_row"]) for row in duplicates}
    capped_sources = {(review.source_file, review.source_row) for review in selection_pool}
    selected_sources = {(review.source_file, review.source_row) for review in selected_reviews}
    review_status: dict[str, dict[str, Any]] = {}
    for review in all_reviews:
        source_key = (review.source_file, review.source_row)
        status_code = "analyzed"
        status_zh = "已进入语义分析"
        condition = condition_decisions.get(f"{review.source_file}:{review.source_row}")
        if condition:
            status_code, status_zh = condition["status_code"], condition["status_zh"]
        elif source_key not in time_filtered_sources:
            status_code = "missing_date_excluded" if not review.review_date else "out_of_time_range"
            status_zh = "缺少日期且配置为排除" if not review.review_date else "超出所选时间范围"
        elif source_key in duplicate_sources:
            status_code, status_zh = "duplicate", "重复评论；语义层去重，统计层保留原始出现次数"
        elif source_key not in capped_sources:
            status_code, status_zh = "over_asin_limit", "超出每个ASIN最大评论量"
        elif source_key not in selected_sources:
            status_code, status_zh = "not_selected_by_mode", "当前分析模式未选择"
        review_status[f"{review.source_file}:{review.source_row}"] = {
            "status_code": status_code,
            "status_zh": status_zh,
            "content_hash": review.content_hash,
            "stable_evidence_id": review.source_review_id or f"{review.asin}:{review.content_hash}",
        }
    for invalid in invalid_rows:
        review_status[f"{invalid['file']}:{invalid['row']}"] = {
            "status_code": "invalid_empty_content",
            "status_zh": "字段无效：评论内容为空",
            "content_hash": "",
            "stable_evidence_id": "",
        }
    raw_rows = []
    for review in kept:
        row = review.to_dict()
        key = (review.asin, review.content_hash)
        row["selected_for_analysis"] = key in selected_keys
        row["selection_reason"] = selection.reasons.get(key, "not_selected")
        condition = condition_decisions.get(f"{review.source_file}:{review.source_row}")
        if condition:
            row["selection_reason"] = condition["reason"]
        row["analysis_key"] = selection.analysis_keys.get(key, "")
        row["original_occurrence_count"] = occurrence_counts[key]
        raw_rows.append(row)
    batch_rows = [batch.to_dict() for batch in batches]
    write_jsonl(run_dir / "raw-reviews.jsonl", raw_rows)
    write_jsonl(run_dir / "batch-plan.jsonl", batch_rows)
    write_json(run_dir / "review-status.json", review_status)
    if invalid_rows:
        write_jsonl(run_dir / "invalid-rows.jsonl", invalid_rows)

    cache_paths: dict[str, str] = {}
    for asin, reviews in by_asin.items():
        cache_dir = workspace / "cache" / "raw" / "file" / asin
        jsonl_path = cache_dir / "reviews.jsonl"
        xlsx_path = cache_dir / "reviews.xlsx"
        write_jsonl(jsonl_path, [item.to_dict() for item in reviews])
        xlsx_writer(xlsx_path, [item.to_dict() for item in reviews], [], cache_only=True)
        source_counts = Counter(item.source_file for item in reviews)
        manifest_text = (
            f"# Raw Review Cache\n\n- ASIN: `{asin}`\n- Generated: `{utc_now()}`\n"
            f"- Schema: `{SCHEMA_VERSION}`\n- Reviews: `{len(reviews)}`\n"
            f"- Sources: `{json.dumps(source_counts, ensure_ascii=False)}`\n"
            "- Credentials: not stored\n"
        )
        (cache_dir / "manifest.md").write_text(manifest_text, encoding="utf-8")
        cache_paths[asin] = str(xlsx_path)

    tiers = {asin: dataset_tier(len(rows)) for asin, rows in by_asin.items()}
    manifest = {
        "run_id": run_id,
        "status": "planned_no_llm",
        "analysis_mode": analysis_mode.upper(),
        "llm_calls": 0,
        "total_source_rows": sum(item["row_count"] for item in input_meta),
        "valid_reviews": len(all_reviews),
        "time_filtered_reviews": len(time_filtered_reviews),
        "time_filter": time_filter,
        "deduplicated_reviews": len(kept),
        "total_reviews": len(kept),
        "selected_reviews": len(selected_reviews),
        "review_funnel": {
            "source_rows": sum(item["row_count"] for item in input_meta),
            "valid_reviews": len(all_reviews),
            "in_time_window": len(time_filtered_reviews),
            "deduplicated_reviews": len(kept),
            "selected_reviews": len(selected_reviews),
            "analyzed_reviews": 0,
            **(
                {
                    "segment_included": int(condition_summary.get("included_reviews") or 0),
                    "segment_excluded": int(condition_summary.get("excluded_reviews") or 0),
                }
                if condition_summary
                else {}
            ),
        },
        "segment_variant_conditions": condition_summary,
        "max_reviews_per_asin": max_reviews_per_asin,
        "cached_reused_reviews": selection.cached_reused,
        "planned_coverage": (
            round(len(selected_reviews) / len(kept), 6) if kept else 0.0
        ),
        "duplicate_reviews": len(duplicates),
        "duplicate_groups": sum(1 for value in occurrence_counts.values() if value > 1),
        "invalid_rows": len(invalid_rows),
        "analyzed_reviews": 0,
        "coverage": 0.0,
        "batch_count": len(batches),
        "max_batch_tokens": max_batch_tokens,
        "max_reviews_per_batch": max_reviews_per_batch,
        "dataset_tiers": tiers,
        "schema_version": SCHEMA_VERSION,
        "planner_version": PLANNER_VERSION,
        "analysis_identity": {
            "schema_version": identity.schema_version,
            "prompt_version": identity.prompt_version,
            "model_id": identity.model_id,
            "model_version": identity.model_version,
            "taxonomy_version": identity.taxonomy_version,
        },
        "inputs": input_meta,
        "cache_xlsx": cache_paths,
        "created_at": started,
    }
    checkpoint = {
        "run_id": run_id,
        "status": "planned_no_llm",
        "version_key": f"{SCHEMA_VERSION}:{PLANNER_VERSION}",
        "analysis_mode": analysis_mode.upper(),
        "analysis_identity": manifest["analysis_identity"],
        "batches": {batch.batch_id: batch.status for batch in batches},
    }
    write_json(run_dir / "manifest.json", manifest)
    write_json(run_dir / "checkpoint.json", checkpoint)

    workbook_path = workspace / "outputs" / run_id / "review-intelligence-plan.xlsx"
    xlsx_writer(workbook_path, raw_rows, batch_rows, manifest=manifest)
    manifest["planning_workbook"] = str(workbook_path)
    write_json(run_dir / "manifest.json", manifest)
    return manifest

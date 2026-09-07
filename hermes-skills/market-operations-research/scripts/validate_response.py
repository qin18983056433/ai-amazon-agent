#!/usr/bin/env python3
"""Validate market-operations-research V2 cleaning and final envelopes."""

from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path
from typing import Any


REQUIRED_KEYS = {
    "schema_version", "request_id", "skill", "status", "stage", "progress",
    "assistant_message", "summary", "marketplaces", "conclusions", "data_quality",
    "cleaning_audit", "evidence_index", "artifacts", "warnings", "errors", "needs_input",
}
VALID_STATUSES = {"completed", "partial", "awaiting_review", "needs_input", "failed"}
MISSING_STATUSES = ("未上架", "数据源无记录", "待人工审核", "AI图片识别，待复核")
REVIEW_TEXT = "请审核当前已清洗完成的表格"
DATA_REVIEW_TEXT = "请下载并人工核对数据汇总表"


def walk(value: Any, path: str = "$") -> list[str]:
    errors: list[str] = []
    if isinstance(value, float) and not math.isfinite(value):
        errors.append(f"{path}: non-finite number")
    elif isinstance(value, dict):
        for key, item in value.items():
            if str(key).lower() in {"upload_url", "download_url", "local_path", "source_path", "stored_path"} and item:
                errors.append(f"{path}.{key}: forbidden transport field")
            errors.extend(walk(item, f"{path}.{key}"))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            errors.extend(walk(item, f"{path}[{index}]"))
    return errors


def validate_artifact(item: Any, expected_type: str, path: str) -> list[str]:
    if not isinstance(item, dict):
        return [f"{path}: artifact must be an object"]
    errors = []
    if item.get("type") != expected_type:
        errors.append(f"{path}.type: expected {expected_type}")
    if item.get("storage") != "cos":
        errors.append(f"{path}.storage: must equal cos")
    if not item.get("object_key"):
        errors.append(f"{path}.object_key: missing")
    if not isinstance(item.get("size_bytes"), int) or item["size_bytes"] <= 0:
        errors.append(f"{path}.size_bytes: must be positive")
    if not re.fullmatch(r"[0-9a-f]{64}", str(item.get("sha256") or "")):
        errors.append(f"{path}.sha256: invalid")
    return errors


def _non_negative_int(value: Any, path: str, errors: list[str]) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        errors.append(f"{path}: must be a non-negative integer")
        return None
    return value


def validate_status_cells(payload: dict[str, Any]) -> list[str]:
    """Reject silent blanks and reconcile final workbook status counts."""
    errors: list[str] = []
    audit = payload.get("status_cell_audit")
    if not isinstance(audit, dict):
        return ["$.status_cell_audit: final response must contain an object"]

    expected = _non_negative_int(audit.get("expected_cells"), "$.status_cell_audit.expected_cells", errors)
    real_values = _non_negative_int(audit.get("real_value_cells"), "$.status_cell_audit.real_value_cells", errors)
    blank_cells = _non_negative_int(audit.get("blank_cells"), "$.status_cell_audit.blank_cells", errors)
    if blank_cells is not None and blank_cells != 0:
        errors.append("$.status_cell_audit.blank_cells: must equal zero")

    raw_counts = audit.get("status_counts")
    if not isinstance(raw_counts, dict):
        errors.append("$.status_cell_audit.status_counts: must be an object")
        raw_counts = {}
    unexpected = set(raw_counts) - set(MISSING_STATUSES)
    if unexpected:
        errors.append(f"$.status_cell_audit.status_counts: unsupported statuses {sorted(unexpected)}")

    counts: dict[str, int] = {}
    for label in MISSING_STATUSES:
        count = _non_negative_int(raw_counts.get(label), f"$.status_cell_audit.status_counts.{label}", errors)
        if count is not None:
            counts[label] = count

    if expected is not None and real_values is not None and len(counts) == len(MISSING_STATUSES):
        if expected != real_values + sum(counts.values()):
            errors.append("$.status_cell_audit: expected_cells does not reconcile with values and statuses")

    summary = payload.get("summary")
    summary_counts = summary.get("status_cell_counts") if isinstance(summary, dict) else None
    if not isinstance(summary_counts, dict):
        errors.append("$.summary.status_cell_counts: final summary must contain reconciled counts")
    elif any(summary_counts.get(label) != counts.get(label) for label in MISSING_STATUSES):
        errors.append("$.summary.status_cell_counts: does not match status_cell_audit")
    return errors


def validate(payload: Any) -> list[str]:
    if not isinstance(payload, dict):
        return ["$: response must be a JSON object"]
    errors = [f"$.{key}: missing required key" for key in sorted(REQUIRED_KEYS - payload.keys())]
    if payload.get("schema_version") != "2.0":
        errors.append("$.schema_version: must equal '2.0'")
    if payload.get("skill") != "market-operations-research":
        errors.append("$.skill: unexpected skill name")
    status = payload.get("status")
    if status not in VALID_STATUSES:
        errors.append("$.status: invalid status")
    for key in ("marketplaces", "conclusions", "evidence_index", "artifacts", "warnings", "errors", "needs_input"):
        if key in payload and not isinstance(payload[key], list):
            errors.append(f"$.{key}: must be an array")

    artifacts = payload.get("artifacts")
    if isinstance(artifacts, list):
        if status == "awaiting_review":
            stage = str(payload.get("stage") or "")
            progress = payload.get("progress")
            if isinstance(progress, dict):
                stage = str(progress.get("stage") or stage)
            if len(artifacts) != 1:
                errors.append("$.artifacts: review stage must contain exactly one artifact")
            elif artifacts:
                errors.extend(validate_artifact(artifacts[0], "review_xlsx" if stage == "data_review" else "cleaned_xlsx", "$.artifacts[0]"))
            if stage == "data_review":
                if DATA_REVIEW_TEXT not in str(payload.get("assistant_message") or ""):
                    errors.append("$.assistant_message: missing mandatory data-review guidance")
                errors.extend(validate_status_cells(payload))
                counts = (payload.get("status_cell_audit") or {}).get("status_counts") or {}
                if sum(int(counts.get(label) or 0) for label in ("待人工审核", "AI图片识别，待复核")) <= 0:
                    errors.append("$.status_cell_audit: data_review requires at least one human-review status")
                if payload.get("conclusions"):
                    errors.append("$.conclusions: must be empty before data review is approved")
            else:
                if REVIEW_TEXT not in str(payload.get("assistant_message") or ""):
                    errors.append("$.assistant_message: missing mandatory human-review guidance")
                audit = payload.get("cleaning_audit")
                if not isinstance(audit, dict) or audit.get("embedded_images_preserved") is not True:
                    errors.append("$.cleaning_audit.embedded_images_preserved: must be true")
        elif status in {"completed", "partial"}:
            if len(artifacts) != 2:
                errors.append("$.artifacts: final stage must contain exactly xlsx and md")
            else:
                by_type = {str(item.get("type")): item for item in artifacts if isinstance(item, dict)}
                for expected_type in ("xlsx", "md"):
                    errors.extend(validate_artifact(by_type.get(expected_type), expected_type, f"$.artifacts[{expected_type}]"))
            errors.extend(validate_status_cells(payload))
            counts = (payload.get("status_cell_audit") or {}).get("status_counts") or {}
            for label in ("待人工审核", "AI图片识别，待复核"):
                if counts.get(label) != 0:
                    errors.append(f"$.status_cell_audit.status_counts.{label}: must equal zero before final report")

    errors.extend(walk(payload))
    return errors


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: validate_response.py <response.json>", file=sys.stderr)
        return 2
    path = Path(sys.argv[1])
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"valid": False, "errors": [str(exc)]}, ensure_ascii=False, indent=2))
        return 1
    errors = validate(payload)
    print(json.dumps({"valid": not errors, "errors": errors}, ensure_ascii=False, indent=2))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())

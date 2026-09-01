#!/usr/bin/env python3
"""Validate the stable envelope returned by market-operations-research."""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from typing import Any


REQUIRED_KEYS = {
    "schema_version",
    "request_id",
    "skill",
    "status",
    "progress",
    "scope",
    "summary",
    "marketplaces",
    "cross_market_comparison",
    "attribute_spec",
    "conclusions",
    "data_quality",
    "evidence_index",
    "artifact_manifest",
    "warnings",
    "errors",
    "needs_input",
}
VALID_STATUSES = {"completed", "partial", "needs_input", "failed"}
VALID_SCOPES = {"category_complete", "category_partial", "keyword_sample", "asin_sample"}


def walk(value: Any, path: str = "$") -> list[str]:
    errors: list[str] = []
    if isinstance(value, float) and not math.isfinite(value):
        errors.append(f"{path}: non-finite number")
    elif isinstance(value, dict):
        for key, item in value.items():
            errors.extend(walk(item, f"{path}.{key}"))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            errors.extend(walk(item, f"{path}[{index}]"))
    return errors


def validate(payload: Any) -> list[str]:
    if not isinstance(payload, dict):
        return ["$: response must be a JSON object"]

    errors = [f"$.{key}: missing required key" for key in sorted(REQUIRED_KEYS - payload.keys())]
    if payload.get("schema_version") != "1.0":
        errors.append("$.schema_version: must equal '1.0'")
    if payload.get("skill") != "market-operations-research":
        errors.append("$.skill: unexpected skill name")
    if payload.get("status") not in VALID_STATUSES:
        errors.append("$.status: invalid status")

    markets = payload.get("marketplaces")
    if not isinstance(markets, list):
        errors.append("$.marketplaces: must be an array")
    else:
        for index, market in enumerate(markets):
            if not isinstance(market, dict):
                errors.append(f"$.marketplaces[{index}]: must be an object")
                continue
            for key in ("code", "currency", "period", "provider", "sample_scope", "sample_count", "limitations"):
                if key not in market:
                    errors.append(f"$.marketplaces[{index}].{key}: missing")
            if market.get("sample_scope") not in VALID_SCOPES:
                errors.append(f"$.marketplaces[{index}].sample_scope: invalid scope")

    conclusions = payload.get("conclusions")
    if not isinstance(conclusions, list):
        errors.append("$.conclusions: must be an array")
    else:
        conclusion_keys = {
            "id", "dimension", "type", "confidence", "evidence",
            "operational_meaning", "risk_or_opportunity", "next_verification",
            "metric_ids", "manual_review_required",
        }
        for index, conclusion in enumerate(conclusions):
            if not isinstance(conclusion, dict):
                errors.append(f"$.conclusions[{index}]: must be an object")
                continue
            for key in sorted(conclusion_keys - conclusion.keys()):
                errors.append(f"$.conclusions[{index}].{key}: missing")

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

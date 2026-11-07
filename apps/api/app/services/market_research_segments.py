"""从市场调研报告里解析（ASIN → 细分市场），并在报告完成时写回 result_json。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any


ASIN_KEYS = {"asin", "父asin", "父体asin", "子asin"}
SEGMENT_KEYS = {"细分市场", "市场细分", "segment", "market segment", "市场", "细分市场名称"}


def parse_segment_mapping_from_xlsx(path: Path) -> tuple[list[str], dict[str, Any]]:
    """扫描所有 sheet，找到同时含 ASIN 与细分市场两列的表，返回 (细分名列表, 归属)。"""
    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=True, data_only=True)
    mapping: dict[str, Any] = {}
    segments: list[str] = []
    try:
        for sheet in workbook.worksheets:
            rows = iter(sheet.iter_rows(values_only=True))
            for values in rows:
                cells = [str(value).strip() if value is not None else "" for value in values]
                lower = [cell.lower() for cell in cells]
                asin_indexes = [i for i, cell in enumerate(lower) if cell.replace(" ", "") in ASIN_KEYS]
                segment_indexes = [i for i, cell in enumerate(lower) if cell in {key.lower() for key in SEGMENT_KEYS}]
                if not asin_indexes or not segment_indexes:
                    continue
                ai, si = asin_indexes[0], segment_indexes[0]
                for row in rows:
                    asin = str(row[ai] or "").strip().upper() if ai < len(row) else ""
                    segment = str(row[si] or "").strip() if si < len(row) else ""
                    if not re.fullmatch(r"B[0-9A-Z]{9}", asin) or not segment:
                        continue
                    if asin in mapping and mapping[asin]["segment"] != segment:
                        raise ValueError("市场调研报告中同一 ASIN 存在冲突的细分归属")
                    mapping[asin] = {"segment": segment, "细分市场": segment}
                    if segment not in segments:
                        segments.append(segment)
                break
    finally:
        workbook.close()
    if not mapping:
        raise ValueError("市场调研报告中未找到同时包含 ASIN 与细分市场的明细表")
    return segments, mapping


def attach_segment_mapping(job: Any, result: dict[str, Any]) -> None:
    """报告完成时把细分归属写进 result_json，后续不再依赖产物文件。"""
    if not isinstance(result, dict):
        return
    if result.get("segments") and result.get("asin_segments"):
        return
    from app.services.market_research_artifacts import ensure_artifact

    try:
        path = ensure_artifact(job, "xlsx")
    except Exception:  # noqa: BLE001 读不到就保持原样
        return
    try:
        segments, mapping = parse_segment_mapping_from_xlsx(path)
    except Exception:  # noqa: BLE001
        return
    result.setdefault("segments", segments)
    result.setdefault("asin_segments", mapping)

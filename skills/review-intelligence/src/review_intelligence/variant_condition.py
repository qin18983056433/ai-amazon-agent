"""细分市场目标变体条件（v1）。

背景：市场调研把某个细分市场的 ASIN 名单交给评论分析。市场模式先按这份 ASIN 清单做
准入，再使用 JSON 中对应 ASIN 的动态属性；不再要求目标评论正文重复出现长度/形状型号。
只有来源文件或评论行能明确指向目标 ASIN 时，才进入该 ASIN 的确定统计；无法确认具体子体
的父体共享评论保留在审计数据中，但不强行归到某个子 ASIN。不预设任何品类词表，也不解析
细分市场的中文名称。

安全边界：
- 只有任务显式传入条件文件时才启用；人工输入 ASIN 的任务不传文件，流程与统计完全不变。
- 被排除的评论仍留在《评论原始数据.xlsx》和处理状态索引里，只是不进语义分析，
  因此不进五维、15 维、证据索引等结论性统计。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from .contracts import ReviewRecord
from .files import read_json
from .variant_routing import dynamic_filter_attributes, normalize_filter_attributes

# 市场调研产物里的字段别名（中英文都接受，兼容镜像 xlsx 的列名）。
_SHAPE_KEYS = ("形状", "shape", "款式", "style")
_LENGTH_KEYS = (
    "尺寸(英寸)", "尺寸（英寸）", "长度(inch)", "长度（inch）",
    "length(inch)", "length（inch）", "尺寸", "长度", "length", "size", "size_inch",
)
# 细分市场名称只区分形状和长度，直径/颜色/件数不参与过滤（避免把同长度的不同包装判成两个市场）。


@dataclass(frozen=True, slots=True)
class Target:
    shape: str = ""
    length: float | None = None
    single_asin: bool = False
    raw: dict[str, Any] | None = None

    def usable(self) -> bool:
        return bool(self.shape) or self.length is not None


def _norm_shape(value: Any) -> str:
    """归一形状值：去掉「型/shape」后缀；取值里带前后缀时取前导形状代号（如 ``J Shape-Black`` → ``J``）。

    不枚举任何具体形状字母或品类词：单字母取值本身就是形状代号，前导单字母后紧跟分隔符
    （空格/连字符）同样按形状代号取，其余原样保留。
    """
    token = re.sub(r"\s+", " ", str(value or "")).strip()
    if not token:
        return ""
    token = re.sub(r"(\s*(型|shape|shaped))$", "", token, flags=re.I).strip(" -_")
    if not token:
        return ""
    if len(token) == 1:
        return token.upper()
    lead = re.match(r"([A-Za-z])(?![A-Za-z])", token)
    return lead.group(1).upper() if lead else token


def _to_inch(value: Any) -> float | None:
    token = str(value or "").strip()
    if not token:
        return None
    match = re.search(
        r"(\d+(?:\.\d+)?(?:\s*/\s*\d+)?)\s*(inch(?:es)?|in\.?|\"|''|'|\u2032|\u2033|英寸|寸|cm|mm|ft|feet)?",
        token,
        re.I,
    )
    if not match:
        return None
    number = match.group(1).replace(" ", "")
    unit = (match.group(2) or "").strip().lower()
    if "/" in number:
        left, _, right = number.partition("/")
        try:
            number_value = float(left) / float(right)
        except (ValueError, ZeroDivisionError):
            return None
    else:
        try:
            number_value = float(number)
        except ValueError:
            return None
    if unit in {"cm", "厘米"}:
        return round(number_value / 2.54, 4)
    if unit in {"mm", "毫米"}:
        return round(number_value / 25.4, 4)
    if unit in {"ft", "feet", "英尺"}:
        return round(number_value * 12, 4)
    return round(number_value, 4)


def _length_from_keys(row: dict[str, Any]) -> float | None:
    lowered = {str(key).strip().lower(): value for key, value in row.items()}
    for key in _LENGTH_KEYS:
        value = row.get(key)
        if value in (None, ""):
            value = lowered.get(key.lower())
        parsed = _to_inch(value)
        if parsed is not None:
            return parsed
    return None


def build_targets(payload: Any) -> tuple[str, dict[str, Target]]:
    """把后端写出的条件文件解析成 {ASIN: Target}。字段缺失时该 ASIN 视为无可用条件。"""
    if not isinstance(payload, dict):
        return "", {}
    segment = str(payload.get("segment") or payload.get("市场细分") or "")
    raw_targets = payload.get("targets") or payload.get("targets_by_asin") or {}
    targets: dict[str, Target] = {}
    if not isinstance(raw_targets, dict):
        return segment, targets
    for asin, item in raw_targets.items():
        asin_token = str(asin).strip().upper()
        if len(asin_token) != 10:
            continue
        if isinstance(item, dict):
            attributes = item.get("attributes") if isinstance(item.get("attributes"), dict) else item
            shape = ""
            for key in _SHAPE_KEYS:
                shape = _norm_shape(attributes.get(key))
                if shape:
                    break
            targets[asin_token] = Target(
                shape=shape, length=_length_from_keys(attributes),
                single_asin=bool(item.get("single_asin")), raw=attributes,
            )
        else:
            targets[asin_token] = Target(shape=_norm_shape(item), raw={})
    return segment, targets


def load_conditions(path: str | Path | None) -> tuple[str, dict[str, Target]]:
    if not path:
        return "", {}
    file_path = Path(path)
    if not file_path.is_file():
        raise ValueError(f"variant condition file not found: {file_path}")
    return build_targets(read_json(file_path))


def _label_attributes(label: str) -> tuple[set[str], set[float]]:
    attributes = normalize_filter_attributes(dynamic_filter_attributes(label))
    shapes: set[str] = set()
    lengths: set[float] = set()
    for item in attributes:
        field = str(item.get("字段") or "")
        if field.startswith("形状"):
            parsed = _norm_shape(item.get("值"))
            if parsed:
                shapes.add(parsed)
        elif field.startswith("尺寸") or field.startswith("长度"):
            parsed = _to_inch(item.get("值"))
            if parsed is not None:
                lengths.add(parsed)
    return shapes, lengths


@dataclass(frozen=True, slots=True)
class Decision:
    status_code: str
    status_zh: str
    reason: str
    matched: bool


def classify(label: str | None, target: Target) -> Decision:
    """按目标条件严格判定单条评论。

    目标条件存在时，只有每个目标维度都在评论型号中明确匹配才纳入。
    缺少型号、缺少目标维度或出现冲突均直接排除并记录原因，避免把
    父体评论池中其它变体混入细分市场结论。
    """
    if not target.usable():
        return Decision("segment_condition_missing", "细分市场未提供可比条件，本条未过滤", "target_unusable", True)
    label_text = str(label or "").strip()
    if target.single_asin and not label_text:
        return Decision(
            "single_asin_condition_matched", "纳入：单独 ASIN 已由市场调研变体条件确认",
            "single_asin_market_condition", True,
        )
    if not label_text:
        return Decision(
            "segment_variant_excluded",
            "未纳入：评论未带型号，无法确认符合细分条件",
            "label_missing",
            False,
        )
    shapes, lengths = _label_attributes(label_text)
    matched: list[str] = []
    conflicts: list[str] = []
    if target.shape:
        if target.shape in shapes:
            matched.append(f"形状={target.shape}型")
        elif shapes:
            conflicts.append(f"形状={'、'.join(sorted(shapes))}")
    if target.length is not None:
        if target.length in lengths:
            matched.append(f"长度={target.length}英寸")
        elif lengths:
            conflicts.append(f"长度={'、'.join(f'{item}英寸' for item in sorted(lengths))}")
    if conflicts:
        return Decision(
            "segment_variant_excluded",
            f"未纳入：型号与细分条件不符（{'；'.join(conflicts)}）",
            "variant_mismatch",
            False,
        )
    # 市场调研已确认该 ASIN 是独立单变体时，评论中的型号串可能只带
    # 颜色/包装等局部属性。缺失目标字段应继承该 ASIN 的市场条件；只有
    # 评论明确出现冲突的形状或长度时才排除，避免把 single_asin 评论误判为缺字段。
    if target.single_asin:
        return Decision(
            "single_asin_condition_matched",
            "纳入：单独 ASIN 已由市场调研变体条件确认",
            "single_asin_market_condition",
            True,
        )
    required = int(bool(target.shape)) + int(target.length is not None)
    if len(matched) == required:
        return Decision("segment_condition_matched", f"纳入：型号符合细分条件（{'；'.join(matched)}）", "variant_matched", True)
    return Decision(
        "segment_variant_excluded",
        "未纳入：型号缺少细分条件字段",
        "variant_unknown",
        False,
    )


def apply_variant_conditions(
    reviews: Iterable[ReviewRecord],
    targets: dict[str, Target],
    *,
    segment: str = "",
) -> tuple[list[ReviewRecord], dict[str, dict[str, Any]], dict[str, Any]]:
    """按市场目标 ASIN 清单筛出可进入分析的评论。

    返回（可分析评论, {file:row 定位 -> 判定}, 汇总）。目标 ASIN 的属性可以为空，
    但不在目标清单的评论不会泄漏进当前细分市场分析。
    """
    eligible: list[ReviewRecord] = []
    decisions: dict[str, dict[str, Any]] = {}
    included = excluded = 0
    per_asin: dict[str, dict[str, Any]] = {}
    covered_asins: set[str] = set()
    uncovered_asins: set[str] = set()
    for review in reviews:
        # Market jobs provide a target row for every imported ASIN. Prefer the
        # review's own ASIN when it is present in that target map; otherwise
        # fall back to the parent pool. This prevents all child reviews from
        # being counted under one parent ASIN.
        review_asin = (review.asin or "").upper()
        parent_asin = (review.parent_asin or "").upper()
        # Routed child input files are authoritative when the CSV row still
        # carries the shared parent ASIN. Prefer the target ASIN encoded in
        # the source filename, then the row ASIN, then the parent fallback.
        source_asin = ""
        source_name = Path(str(review.source_file or "")).stem.upper()
        match = re.search(r"(?:MCP|RAG)-([A-Z0-9]{10})", source_name)
        if match:
            source_asin = match.group(1)
        candidates = (source_asin, review_asin, parent_asin)
        scope_asin = next((item for item in candidates if item in targets), next((item for item in candidates if item), ""))
        target = targets.get(scope_asin)
        # Market-mode scope is an allow-list, not a hint.  A review whose
        # source/row ASIN cannot be mapped to a target ASIN must never leak
        # into the selected segment merely because its parent pool happened
        # to contain it.  Keep the decision in the audit data so the raw
        # review remains traceable, but exclude it from semantic analysis.
        if target is None:
            excluded += 1
            uncovered_asins.add(scope_asin)
            decisions[f"{review.source_file}:{review.source_row}"] = {
                "status_code": "outside_market_targets",
                "status_zh": "未纳入：不在当前细分市场目标 ASIN 清单",
                "reason": "asin_not_in_market_targets",
                "label": review.variant_label or "",
                "scope_asin": scope_asin,
            }
            continue
        explicit_target = source_asin in targets or review_asin in targets
        # A row that only inherits a target parent from ``parent_asin`` is a
        # shared/ambiguous pool row, not proof that the review belongs to the
        # parent product. Keep it auditable but out of the parent's concrete
        # ASIN statistics; only an explicit source/row ASIN may pass.
        if not explicit_target and parent_asin in targets:
            excluded += 1
            bucket = per_asin.setdefault(
                parent_asin,
                {
                    "asin": parent_asin,
                    "形状": targets[parent_asin].shape or "",
                    "长度英寸": targets[parent_asin].length,
                    "纳入": 0,
                    "排除": 0,
                    "排除原因": {},
                },
            )
            bucket["排除"] += 1
            bucket["排除原因"]["shared_parent_unresolved"] = bucket["排除原因"].get("shared_parent_unresolved", 0) + 1
            decisions[f"{review.source_file}:{review.source_row}"] = {
                "status_code": "shared_parent_unresolved",
                "status_zh": "未纳入：父体共享评论无法确认具体 ASIN",
                "reason": "shared_parent_unresolved",
                "label": review.variant_label or "",
                "scope_asin": parent_asin,
            }
            continue
        covered_asins.add(scope_asin)
        bucket = per_asin.setdefault(
            scope_asin,
            {
                "asin": scope_asin,
                "形状": target.shape or "",
                "长度英寸": target.length,
                "纳入": 0,
                "排除": 0,
                "排除原因": {},
            },
        )
        # A market-imported file already represents one target ASIN whose
        # shape/length came from the market-research JSON. Review text often
        # contains only color, packaging, or no variant label at all; asking
        # it to repeat the full model would incorrectly discard that ASIN's
        # own comments. Apply strict label matching only to shared parent
        # pools, not to an explicitly routed target-ASIN file.
        if explicit_target:
            included += 1
            bucket["纳入"] += 1
            eligible.append(review)
            continue
        decision = classify(review.variant_label, target)
        if decision.matched:
            included += 1
            bucket["纳入"] += 1
            eligible.append(review)
            continue
        excluded += 1
        bucket["排除"] += 1
        bucket["排除原因"][decision.reason] = bucket["排除原因"].get(decision.reason, 0) + 1
        decisions[f"{review.source_file}:{review.source_row}"] = {
            "status_code": decision.status_code,
            "status_zh": decision.status_zh,
            "reason": decision.reason,
            "label": review.variant_label or "",
            "scope_asin": scope_asin,
        }
    summary = {
        "segment": segment,
        "enabled": True,
        "targets": len(targets),
        "covered_asins": sorted(covered_asins),
        "uncovered_asins": sorted(uncovered_asins),
        "included_reviews": included,
        "excluded_reviews": excluded,
        "per_asin": [per_asin[key] for key in sorted(per_asin)],
    }
    return eligible, decisions, summary

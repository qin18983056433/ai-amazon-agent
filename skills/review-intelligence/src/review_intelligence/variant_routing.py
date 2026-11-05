from __future__ import annotations

import csv
import hashlib
import re
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable

_ASIN_RE = re.compile(r"\b[A-Z0-9]{10}\b", re.I)
_TOKEN_RE = re.compile(r"[a-z]+|\d+(?:\.\d+)?(?:/\d+)?|[\u4e00-\u9fff]+", re.I)
_MEASURE_RE = re.compile(r"(\d+(?:\.\d+)?(?:\s*/\s*\d+)?)[\s-]*(inch(?:es)?|in\.?|\"|'{1,2}|\u2032{1,2}|\u2033|cm|mm|ft|feet|oz|ounces?|lb|lbs|pounds?|kg|gb|g|ml|l|tb|watts?|w|volts?|v|packs?|pcs?|pieces?|count|ct|件|个|只|支|条|片|包|套|副|英寸|厘米|毫米|英尺)(?:\b|(?<=\"|'|\u2032|\u2033))", re.I)
_PAIR_RE = re.compile(r"(?:^|[|;,])\s*([a-z\u4e00-\u9fff][a-z0-9 _\-/\u4e00-\u9fff]{0,30})\s*:\s*([^|;,]+)", re.I)
_ATTRIBUTE_KEYS = {"variant", "variation", "attribute", "option", "size", "color", "colour", "style", "model", "material", "capacity", "compatibility", "compatible", "pattern", "dimension", "length", "width", "height", "diameter", "shape", "pack", "count"}
_ATTRIBUTE_KEYS_ZH = ("规格", "型号", "变体", "尺寸", "颜色", "款式", "材质", "容量", "适配", "长度", "宽度", "高度", "直径", "形状", "数量")
_NOISE = {"size", "color", "colour", "style", "model", "variant", "variation", "option", "pack", "count", "pcs", "piece", "pieces", "inch", "inches", "the", "and", "for", "with", "product", "amazon", "规格", "型号", "变体", "尺寸", "颜色", "款式", "数量"}
_COUNT_UNITS = {"count", "pack", "packs", "pc", "pcs", "piece", "pieces", "ct"}
_FIELD_ALIASES = {
    "color": "颜色", "colour": "颜色",
    "shape": "形状", "style": "款式", "pattern": "图案",
    "size": "尺寸", "dimension": "尺寸", "dimensions": "尺寸",
    "length": "长度", "width": "宽度", "height": "高度", "diameter": "直径",
    "material": "材质", "capacity": "容量", "volume": "容量",
    "model": "型号", "compatibility": "适配对象", "compatible": "适配对象",
    "setname": "款式",
    "pack": "包装数量", "count": "包装数量", "quantity": "包装数量",
    "件数": "包装数量", "数量": "包装数量",
    "flavor": "口味", "flavour": "口味", "scent": "香型",
}

_TITLE_FIELD_NAMES = {
    "商品标题", "商品名称", "产品标题", "产品名称", "标题",
    "product title", "product name", "title", "name",
}


def _is_product_title_field(value: Any) -> bool:
    """完整商品标题只保留为原始证据，不作为变体筛选字段。"""
    token = re.sub(r"\s+", " ", str(value or "").strip().lower())
    return token in _TITLE_FIELD_NAMES


def _without_product_title_fields(items: Iterable[dict[str, Any]] | None) -> list[dict[str, Any]]:
    return [dict(item) for item in (items or []) if not _is_product_title_field(item.get("字段"))]


@dataclass(frozen=True, slots=True)
class VariantSpec:
    raw: str = ""
    terms: tuple[str, ...] = ()
    measurements: tuple[str, ...] = ()
    attribute_pairs: tuple[str, ...] = ()

    def known_count(self) -> int:
        return len(set(self.terms) | set(self.measurements) | set(self.attribute_pairs))


@dataclass(frozen=True, slots=True)
class RouteDecision:
    parent_asin: str
    assigned_asin: str | None
    status: str
    reason: str
    score: int
    review_spec: VariantSpec


def _spec_from_dict(value: Any) -> VariantSpec:
    if not isinstance(value, dict):
        return VariantSpec()
    return VariantSpec(
        raw=str(value.get("raw") or ""),
        terms=tuple(str(item) for item in value.get("terms", []) if item),
        measurements=tuple(str(item) for item in value.get("measurements", []) if item),
        attribute_pairs=tuple(str(item) for item in value.get("attribute_pairs", []) if item),
    )


def _norm(value: str) -> str:
    return re.sub(r"\s+", "", value.lower().replace("grey", "gray"))


def _is_attribute_key(value: Any) -> bool:
    raw = str(value)
    separated = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", raw).lower()
    tokens = set(re.findall(r"[a-z]+", separated))
    return bool(tokens & _ATTRIBUTE_KEYS) or any(token in raw for token in _ATTRIBUTE_KEYS_ZH)


# 单位词表是跨品类通用词汇（长度/重量/容量/计数…），与具体产品无关。
# 单一事实来源：解析（_unit）与展示（_display_measure）共用，人工补充变体也复用同一张表。
UNIT_ALIASES = {
    '"': "in", "inch": "in", "inches": "in",
    # 电商标题/变体串里常见 12'' 表示英寸（两个撇号），与 " 同义。
    "'": "in", "''": "in", "\u2032": "in", "\u2033": "in",
    "feet": "ft", "ounce": "oz", "ounces": "oz",
    "lbs": "lb", "pound": "lb", "pounds": "lb",
    "watt": "w", "watts": "w", "volt": "v", "volts": "v",
    "pack": "count", "packs": "count", "pc": "count", "pcs": "count",
    "piece": "count", "pieces": "count", "ct": "count",
    "件": "count", "个": "count", "只": "count", "支": "count",
    "条": "count", "片": "count", "包": "count", "套": "count", "副": "count",
    "英寸": "in", "厘米": "cm", "毫米": "mm", "英尺": "ft",
}
UNIT_DISPLAY_LABELS = {
    "in": "英寸", "ft": "英尺", "cm": "厘米", "mm": "毫米",
    "count": "件", "oz": "盎司", "lb": "磅", "kg": "千克",
    "g": "克", "ml": "毫升", "l": "升", "gb": "GB", "tb": "TB",
    "w": "瓦", "v": "伏",
    # 中文计数词同样落到 count，运营可以直接写“10个/10只/10条”。
    "个": "count", "只": "count", "支": "count", "条": "count",
    "片": "count", "包": "count", "套": "count", "副": "count",
}


_MEASURE_FAMILY = {
    "in": "尺寸", "inch": "尺寸", "cm": "尺寸", "mm": "尺寸", "ft": "尺寸", "m": "尺寸", "yd": "尺寸",
    "ml": "容量", "l": "容量", "oz": "重量", "lb": "重量", "kg": "重量", "g": "重量",
}


def _canonical_attribute_name(raw_field: Any, original_field: Any = "") -> str:
    """Collapse generic provider/model aliases into one display field."""
    candidate = str(original_field or raw_field or "").strip()
    candidate = re.sub(r"(?:\s*[_-]?\s*\d+)$", "", candidate)
    compact = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", candidate.lower()).strip()
    tokens = set(compact.split())
    aliased = next((label for token, label in _FIELD_ALIASES.items() if token in tokens), "")
    if not aliased:
        aliased = next((label for token, label in _FIELD_ALIASES.items() if token in compact), "")
    if aliased:
        return aliased
    if "numberofitems" in compact or tokens & {"quantity", "count", "pack", "packs", "包装数量", "数量"}:
        return "包装数量"
    if tokens & {"color", "colour", "颜色"}:
        return "颜色"
    if tokens & {"shape", "形状"}:
        return "形状"
    if tokens & {"size", "dimension", "dimensions", "尺寸", "规格"}:
        return "尺寸"
    if tokens & {"length", "长度"}:
        return "长度"
    if tokens & {"width", "宽度"}:
        return "宽度"
    if tokens & {"height", "高度"}:
        return "高度"
    if tokens & {"diameter", "直径"}:
        return "直径"
    return candidate or "属性"


def _unit(value: str) -> str:
    token = _norm(value).rstrip(".")
    return UNIT_ALIASES.get(token, token)


def parse_variant_spec(value: Any) -> VariantSpec:
    """Build a product-agnostic signature from the provider's raw variant text."""
    text = str(value or "").strip()
    measurements = tuple(sorted({f"{_norm(number)}:{_unit(unit)}" for number, unit in _MEASURE_RE.findall(text)}))
    pairs = tuple(sorted({f"{_norm(key)}={_norm(raw)}" for key, raw in _PAIR_RE.findall(text) if raw.strip()}))
    terms = tuple(sorted({_norm(token) for token in _TOKEN_RE.findall(text) if _norm(token) not in _NOISE}))
    return VariantSpec(text, terms, measurements, pairs)


def _display_measure(number: str, unit: str) -> str:
    normalized_unit = _unit(unit)
    compact_number = re.sub(r"\s+", "", number)
    return f"{compact_number}{UNIT_DISPLAY_LABELS.get(normalized_unit, normalized_unit)}"


def _canonical_field(raw_key: str, raw_value: str, *, measure_unit: str = "", ordinal: int = 1, total: int = 1) -> str:
    key = re.sub(r"[^a-z\u4e00-\u9fff]+", " ", raw_key.lower()).strip()
    canonical = next((label for token, label in _FIELD_ALIASES.items() if token in key.split()), "")
    if not canonical:
        canonical = next((label for token, label in _FIELD_ALIASES.items() if token in key), raw_key.strip() or "属性")
    unit = _unit(measure_unit) if measure_unit else ""
    if unit == "count":
        return "包装数量"
    # provider 的复合取值会把尺寸类测量塞进非尺寸字段（例如 Color 里的 6mm），
    # 测量值一律按单位族命名，避免把 "6mm" 标成颜色。
    family = _MEASURE_FAMILY.get(unit)
    if family and canonical not in {family, "容量", "重量"}:
        canonical = family
    if unit in {"ml", "l"}:
        return "容量" if total == 1 else f"容量{ordinal}"
    if unit in {"oz", "lb", "kg", "g"} and canonical not in {"容量", "尺寸"}:
        return "重量" if total == 1 else f"重量{ordinal}"
    if canonical == "尺寸" and total > 1:
        return f"尺寸{ordinal}"
    return canonical if total == 1 else f"{canonical}{ordinal}"


def _display_option(raw_key: str, value: str) -> tuple[str, str]:
    cleaned = re.sub(r"\s+", " ", value).strip()
    normalized = cleaned.lower().replace("grey", "gray")
    if normalized in {"x", "by", "×"}:
        return "", ""
    field = _canonical_field(raw_key, cleaned)
    # 只有来源里明确写了形状（J Shape / U-shaped / "形状: J"）才算形状；
    # 不再把"颜色/尺寸/款式 + 单个字母"猜成 X型 —— 那会把背包这类单字母代号
    # （A/B/C/D/E/P/Q）误判成形状，产生 A型/B型 这种噪声维度。
    if "shape" in normalized:
        # 明确写了形状才认：J Shape / U-shaped / "形状: J"；字母代号（A/B/C/D…）不再被当成形状
        letter = re.search(r"\b([a-z])\s*[- ]?\s*shaped?\b", normalized)
        if letter:
            return "形状", f"{letter.group(1).upper()}型"
        shape = re.sub(r"\bshaped?\b", "", normalized, flags=re.I).strip(" -_")
        if shape:
            return "形状", f"{shape.upper()}型" if len(shape) == 1 else shape
    if field == "形状" and re.fullmatch(r"[a-z]", normalized):
        return "形状", f"{cleaned.upper()}型"
    return field, cleaned


def dynamic_filter_attributes(value: Any, *, source: str = "MCP变体字段") -> list[dict[str, str]]:
    """Extract provider-defined filter dimensions without assuming a product category.

    Compound provider values are split by their own structure. Measurements receive
    stable ordinal names within the provider field, so the same routine works for
    apparel, electronics, home goods, and other categories.
    """
    text = str(value or "").strip()
    if not text:
        return []
    attributes: list[dict[str, str]] = []
    pairs = [(key.strip(), raw.strip()) for key, raw in _PAIR_RE.findall(text) if raw.strip()]
    confidence = "高" if pairs else "中（标题补充）"
    if not pairs:
        pairs = [("规格", text)]
        source = "商品标题补充"
    for raw_key, raw_value in pairs:
        measures = list(_MEASURE_RE.findall(raw_value))
        unit_counts = Counter(_unit(unit) for _, unit in measures)
        unit_seen: Counter[str] = Counter()
        for number, unit in measures:
            normalized_unit = _unit(unit)
            unit_seen[normalized_unit] += 1
            measure_total = sum(unit_counts.values()) - unit_counts.get("count", 0)
            measure_ordinal = sum(1 for seen_unit, seen_count in unit_seen.items() if seen_unit != "count" for _ in range(seen_count))
            field = _canonical_field(raw_key, raw_value, measure_unit=unit, ordinal=measure_ordinal, total=max(1, measure_total))
            attributes.append({"字段": field, "值": _display_measure(number, unit), "来源": source, "置信度": confidence})

        residual = _MEASURE_RE.sub(" ", raw_value)
        # 明确的形状写法先单独取出来（J Shape / U-shaped），避免被连字符拆成 "U" + "shaped" 这种碎片
        letter_shape = re.search(r"\b([a-z])\s*[- ]?\s*shaped?\b", residual, re.I)
        if letter_shape:
            attributes.append({
                "字段": "形状", "值": f"{letter_shape.group(1).upper()}型",
                "来源": source, "置信度": confidence,
            })
            residual = f"{residual[:letter_shape.start()]} {residual[letter_shape.end():]}"
        parts = [] if source == "商品标题补充" else [part.strip(" ()[]") for part in re.split(r"\s*[|;/,-]\s*", residual) if part.strip(" ()[]")]
        for index, part in enumerate(parts, start=1):
            if not re.search(r"[a-z\u4e00-\u9fff]", part, re.I):
                continue
            # "Black-p"/"Red-a" 这类连字符后缀是颜色代号的一部分，不是独立属性：
            # 跳过它，避免生成 "p"/"a" 这种噪声维度（曾表现为"形状 P型"或"颜色2=a"）。
            if len(part) == 1 and index > 1 and re.search(rf"\S-\s*{re.escape(part)}(?![A-Za-z])", raw_value):
                continue
            # 小写 1–2 个字母的碎片（ab / m / q）同样是拆分残渣，不作为维度值；
            # 保留大写代号（BK / AB 这类），避免误伤真实短码。
            if index > 1 and re.fullmatch(r"[a-z]{1,2}", part):
                continue
            field, part = _display_option(raw_key, part)
            if not part:
                continue
            if any(item["字段"] == field for item in attributes):
                field = f"{field}{index}"
            attributes.append({"字段": field, "值": part, "来源": source, "置信度": confidence})

    # Product titles often expose a categorical form without a provider key,
    # for example "J Hook" or "U-shaped".  Capture the grammatical pattern
    # instead of maintaining a product-specific list of shapes.
    if source == "商品标题补充":
        shape_match = re.search(r"\b([a-z])\s*[- ]?\s*(?:shape(?:d)?|hook)\b", text, re.I)
        if shape_match:
            attributes.append({
                "字段": "形状",
                "值": f"{shape_match.group(1).upper()}型",
                "来源": source,
                "置信度": confidence,
            })

    unique: dict[tuple[str, str], dict[str, str]] = {}
    for item in attributes:
        key = (_norm(item["字段"]), _norm(item["值"]))
        unique.setdefault(key, item)
    return list(unique.values())


def review_variant_attributes(rows: Iterable[dict[str, Any]], *, source: str = "MCP变体字段") -> tuple[dict[str, Any], list[dict[str, str]]]:
    """按评论自带的原始「型号」字段汇总变体属性。

    直连子体（child_direct）的 ASIN 没有可路由的变体关系，但 provider 的每条评论都带着
    自己的型号/变体串（例如 ``Size: 12In-16Pcs | Color: Black``）。这里按出现频次汇总：
    每个字段取最高频取值填进 ``动态筛选属性``，全部取值进 ``可选值``，识别规格取并集。
    抽取完全复用 ``dynamic_filter_attributes``，不预设任何品类词表或产品专有取值。
    """
    counter: Counter[str] = Counter()
    for row in rows or []:
        raw = str(row.get("型号") or "").strip()
        if raw:
            counter[raw] += 1
    if not counter:
        return {}, []
    ordered = counter.most_common()
    specs = [parse_variant_spec(raw) for raw, _ in ordered]
    merged = VariantSpec(
        raw=ordered[0][0],
        terms=tuple(dict.fromkeys(term for spec in specs for term in spec.terms)),
        measurements=tuple(dict.fromkeys(item for spec in specs for item in spec.measurements)),
        attribute_pairs=tuple(dict.fromkeys(item for spec in specs for item in spec.attribute_pairs)),
    )
    per_field: dict[str, Counter[str]] = {}
    for raw, weight in ordered:
        for item in normalize_filter_attributes(dynamic_filter_attributes(raw, source=source)):
            per_field.setdefault(str(item["字段"]), Counter())[str(item["值"])] += weight
    attributes: list[dict[str, str]] = []
    for field, values in per_field.items():
        ranked = values.most_common()
        attributes.append({
            "字段": field, "值": ranked[0][0], "来源": source, "置信度": "高",
            "可选值": [value for value, _ in ranked],
        })
    attributes.sort(key=lambda item: (-sum(per_field[str(item["字段"])].values()), str(item["字段"])))
    return asdict(merged), attributes


def normalize_filter_attributes(value: Any) -> list[dict[str, str]]:
    """Upgrade stored/provider attributes to the current Chinese facet schema."""
    if not isinstance(value, list):
        return []

    def split_compound_value(
        raw_field: str,
        raw_value: str,
        *,
        source: str,
        confidence: str,
    ) -> list[dict[str, str]]:
        """Split measurements out of a model/provider compound value.

        Variant providers and the model sometimes return a whole SKU string in
        one field, for example ``Color: Black-8pcs-12inch`` or
        ``Style: 8Pcs 8in Tent Stakes and Hammer``.  The original field is not
        allowed to keep the count/size text after it has been classified.
        """
        if not _MEASURE_RE.search(raw_value):
            return []
        canonical = _canonical_attribute_name(raw_field, raw_field)
        if canonical in {"尺寸", "长度", "宽度", "高度", "直径", "包装数量", "容量", "重量"}:
            return []
        expanded = dynamic_filter_attributes(f"{canonical}: {raw_value}", source=source)
        for item in expanded:
            item["置信度"] = confidence
            if item.get("字段") == "颜色":
                residual = str(item.get("值") or "").strip()
                if len(residual.split()) > 1 or re.search(r"[+&/]", residual):
                    item["字段"] = "款式"
        return expanded

    normalized: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    raw_option_values: dict[str, list[str]] = {}
    for item in value:
        if isinstance(item, dict):
            raw_field = str(item.get("字段") or "").strip()
            raw_value = str(item.get("值") or "").strip()
            base = re.split(r"[·._ -]", raw_field, maxsplit=1)[0].lower()
            if re.search(r"(?:选项|option)\d*$", raw_field, re.I):
                raw_option_values.setdefault(base, []).append(raw_value)
    for raw in value:
        if not isinstance(raw, dict) or not raw.get("字段") or not raw.get("值"):
            continue
        raw_field, raw_value = str(raw["字段"]).strip(), str(raw["值"]).strip()
        canonical_hint = raw.get("原始筛选字段") or raw.get("原始字段") or ""
        numbered = re.fullmatch(r"尺寸(?:\([^)]*\))?(\d+)", raw_field, re.I)
        match = _MEASURE_RE.fullmatch(raw_value.strip())
        display_value = _display_measure(*match.groups()) if match else raw_value
        expanded = split_compound_value(
            raw_field,
            raw_value,
            source=str(raw.get("来源") or "模型判定"),
            confidence=str(raw.get("置信度") or "中（待确认）"),
        )
        if expanded:
            for item in expanded:
                item.setdefault("原始筛选字段", canonical_hint or raw_field)
                item.setdefault("字段来源", raw.get("字段来源") or "确定性解析")
                if raw.get("原始值"):
                    item.setdefault("原始值", raw["原始值"])
                key = (_norm(item["字段"]), _norm(item["值"]))
                if key in seen:
                    continue
                seen.add(key)
                normalized.append(item)
            continue
        if numbered:
            unit = _unit(match.group(2)) if match else ""
            field = "容量" if unit in {"ml", "l"} else f"尺寸{numbered.group(1)}"
        elif re.search(r"(?:选项|option)\d*$", raw_field, re.I):
            option_base = re.split(r"[·._ -]", raw_field, maxsplit=1)[0]
            field, display_value = _display_option(option_base, raw_value)
            options = raw_option_values.get(option_base.lower(), [])
            if str(raw_value).strip().lower() in {"x", "×"}:
                continue
            if re.search(r"size$", option_base, re.I) and re.fullmatch(r"[A-Za-z]", raw_value) and any(str(item).strip().lower() in {"x", "×"} for item in options):
                field, display_value = "形状", f"{raw_value.upper()}型"
            elif re.search(r"color|colour", option_base, re.I) and re.fullmatch(r"[A-Za-z]", raw_value) and any(len(str(item).strip()) > 1 for item in options):
                continue
        else:
            field = _canonical_attribute_name(raw_field, canonical_hint)
            if field == "属性":
                field = _canonical_field(raw_field, raw_value, measure_unit=match.group(2) if match else "")
            # Generic provider pattern: a Size option group containing a
            # separator ``x`` and a single-letter option denotes a shape
            # component; a Color group with a registered multi-character color
            # treats the repeated single-letter token as noise. This is a
            # structural rule, not a product/category vocabulary.
            base = re.split(r"[·._ -]", raw_field, maxsplit=1)[0].lower()
            options = raw_option_values.get(base, [])
            if re.search(r"size$", base, re.I) and re.fullmatch(r"[A-Za-z]", raw_value) and any(str(item).strip().lower() in {"x", "×"} for item in options):
                field, display_value = "形状", f"{raw_value.upper()}型"
            elif re.search(r"color|colour", base, re.I) and re.fullmatch(r"[A-Za-z]", raw_value) and any(len(str(item).strip()) > 1 for item in options):
                continue
        if field and not re.fullmatch(r"尺寸\d+", field):
            field = _canonical_attribute_name(field, canonical_hint or field)
        if not field or not display_value:
            continue
        key = (_norm(field), _norm(display_value))
        if key in seen:
            continue
        seen.add(key)
        normalized.append({**raw, "字段": field, "值": display_value})
    return normalized


def facet_field_samples(summary: list[dict[str, Any]], *, max_values: int | None = 12) -> list[dict[str, Any]]:
    """Collect task-level field/value evidence for model normalization.

    ``None`` means all distinct values from all ASINs.  Callers that need a
    bounded prompt can retain the default; the production manual-ASIN path uses
    the complete set so a value present on only one child is not lost.
    """
    fields: dict[str, dict[str, Any]] = {}
    for row in summary:
        for item in normalize_filter_attributes(row.get("动态筛选属性")):
            field = str(item["字段"])
            sample = fields.setdefault(field, {"source_field": field, "values": [], "variants": 0})
            sample["variants"] += 1
            value = str(item["值"])
            if value not in sample["values"] and (max_values is None or len(sample["values"]) < max_values):
                sample["values"].append(value)
    return sorted(fields.values(), key=lambda item: (-item["variants"], item["source_field"]))


def validate_facet_schema(payload: Any, source_fields: set[str]) -> dict[str, str]:
    """Accept renames only; the model cannot create, drop or rewrite source values."""
    if not isinstance(payload, dict) or not isinstance(payload.get("fields"), list):
        raise ValueError("attribute schema fields must be an array")
    mapping: dict[str, str] = {}
    for item in payload["fields"]:
        if not isinstance(item, dict):
            raise ValueError("attribute schema item must be an object")
        source, target = str(item.get("source_field") or "").strip(), str(item.get("canonical_zh") or "").strip()
        if source not in source_fields or source in mapping:
            raise ValueError("attribute schema contains unknown or duplicate source field")
        if not target or len(target) > 12 or not re.search(r"[\u4e00-\u9fff]", target):
            raise ValueError("attribute schema canonical_zh must be concise Chinese")
        mapping[source] = target
    if set(mapping) != source_fields:
        raise ValueError("attribute schema must map every source field exactly once")
    return mapping


def apply_facet_schema(summary: list[dict[str, Any]], mapping: dict[str, str]) -> list[dict[str, Any]]:
    """Apply a validated task-level field map without changing attribute values."""
    for row in summary:
        attributes = normalize_filter_attributes(row.get("动态筛选属性"))
        for item in attributes:
            item["原始筛选字段"] = item["字段"]
            item["字段"] = mapping.get(str(item["字段"]), str(item["字段"]))
            item["字段来源"] = "任务级模型属性架构" if str(item["原始筛选字段"]) in mapping else "确定性解析"
        row["动态筛选属性"] = attributes
    return summary


def _merge_specs(primary: VariantSpec, fallback: VariantSpec) -> VariantSpec:
    if primary.known_count() == 0:
        return fallback
    return VariantSpec(
        raw=primary.raw or fallback.raw,
        terms=tuple(dict.fromkeys([*primary.terms, *fallback.terms])),
        measurements=tuple(dict.fromkeys([*primary.measurements, *fallback.measurements])),
        attribute_pairs=tuple(dict.fromkeys([*primary.attribute_pairs, *fallback.attribute_pairs])),
    )


def _measurement_map(spec: VariantSpec) -> dict[str, set[str]]:
    result: dict[str, set[str]] = {}
    for value in spec.measurements:
        number, _, unit = value.partition(":")
        result.setdefault(unit, set()).add(number)
    return result


def _measurement_conflict(review: VariantSpec, child: VariantSpec) -> bool:
    left, right = _measurement_map(review), _measurement_map(child)
    return any(unit in right and values.isdisjoint(right[unit]) for unit, values in left.items())


def route_review(parent_asin: str, review_variant: Any, child_specs: dict[str, VariantSpec]) -> RouteDecision:
    review = parse_variant_spec(review_variant)
    if review.known_count() == 0:
        return RouteDecision(parent_asin, None, "unidentified", "评论未提供可识别的变体型号", 0, review)
    sibling_count = max(1, len(child_specs))
    term_frequency = Counter(term for spec in child_specs.values() for term in set(spec.terms))
    pair_frequency = Counter(term for spec in child_specs.values() for term in set(spec.attribute_pairs))
    candidates: list[tuple[int, int, str]] = []
    for asin, child in child_specs.items():
        if _measurement_conflict(review, child):
            continue
        measurements = set(review.measurements) & set(child.measurements)
        pairs = {x for x in review.attribute_pairs if x in child.attribute_pairs and pair_frequency[x] < sibling_count}
        terms = {x for x in review.terms if x in child.terms and term_frequency[x] < sibling_count}
        score = len(measurements) * 8 + len(pairs) * 5 + len(terms) * 2
        if score:
            candidates.append((score, len(measurements) + len(pairs) + len(terms), asin))
    if not candidates:
        shared_only = any(
            set(review.terms) & set(child.terms) or set(review.attribute_pairs) & set(child.attribute_pairs)
            for child in child_specs.values()
        )
        if shared_only:
            return RouteDecision(parent_asin, None, "ambiguous", "评论型号只包含多个子体共有属性，未强行归属", 0, review)
        return RouteDecision(parent_asin, None, "low_relevance", "评论型号无法唯一匹配任何子体动态属性", 0, review)
    candidates.sort(reverse=True)
    score, matches, asin = candidates[0]
    if sum(item[:2] == (score, matches) for item in candidates) > 1:
        return RouteDecision(parent_asin, None, "ambiguous", "多个子体动态属性匹配得分相同，未强行归属", score, review)
    measurement_complete = bool(review.measurements) and set(review.measurements).issubset(child_specs[asin].measurements)
    status = "exact" if measurement_complete else "partial"
    return RouteDecision(parent_asin, asin, status, "动态属性唯一匹配" if status == "exact" else "动态属性唯一部分匹配", score, review)


def _objects(value: Any) -> Iterable[dict[str, Any]]:
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _objects(child)
    elif isinstance(value, list):
        for child in value:
            yield from _objects(child)


_NAME_KEYS = ("dimension", "name", "field", "attribute", "key", "维度", "字段", "属性")
_VALUE_KEYS = ("value", "option", "text", "取值", "值")


def _first_scalar(item: dict[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        value = item.get(key)
        if isinstance(value, (str, int, float)) and str(value).strip():
            return str(value).strip()
    return ""


def _walk_without_foreign_asins(value: Any) -> Iterable[dict[str, Any]]:
    """遍历嵌套节点，但遇到"自带 ASIN 的节点"就停住（不下钻）。

    这类节点属于另一个商品（如变体分布里的子体），它自己那一轮会解析；
    继续下钻会把子体的属性算到父体头上。
    """
    if isinstance(value, dict):
        if str(value.get("asin") or value.get("ASIN") or "").strip():
            return
        yield value
        for child in value.values():
            yield from _walk_without_foreign_asins(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_without_foreign_asins(child)


def _attribute_text(item: dict[str, Any]) -> str:
    """从 provider 变体/商品节点里取出可比较的属性文本。

    兼容两种 provider 形态：``{"Color": "Black"}`` 这类键值对，以及
    ``{"dimension": "Color", "value": "Black"}`` 这类"名称+取值"对象（西柚变体关系用后者）。
    标题只作为文本来源之一，不再作为唯一来源——否则子体标题雷同时无法归属。
    """
    values: list[str] = []
    for key, value in item.items():
        if str(key).lower() in {"title", "标题"} and isinstance(value, str) and value.strip():
            values.append(value)
            continue
        if isinstance(value, (dict, list)):
            for nested in _walk_without_foreign_asins(value):
                name = _first_scalar(nested, _NAME_KEYS)
                raw = _first_scalar(nested, _VALUE_KEYS)
                if name and raw:
                    values.append(f"{name}: {raw}")
                else:
                    values.extend(f"{k}: {v}" for k, v in nested.items() if isinstance(v, (str, int, float)) and _is_attribute_key(k))
            continue
        if _is_attribute_key(key) and isinstance(value, (str, int, float)) and str(value).strip():
            values.append(f"{key}: {value}")
    return " | ".join(values)


def product_descriptors(payload: Any) -> dict[str, dict[str, str]]:
    result: dict[str, dict[str, str]] = {}
    for item in _objects(payload):
        asin = str(item.get("asin") or item.get("ASIN") or "").upper()
        if not _ASIN_RE.fullmatch(asin):
            continue
        title = str(item.get("title") or item.get("标题") or "").strip()
        descriptor = _attribute_text(item) or title
        if title or descriptor:
            previous = result.get(asin, {"title": "", "descriptor": ""})
            result[asin] = {"title": title or previous["title"], "descriptor": " | ".join(filter(None, [previous["descriptor"], descriptor]))}
    return result


def product_titles(payload: Any) -> dict[str, str]:
    return {asin: row["title"] for asin, row in product_descriptors(payload).items()}


# 字段来源优先级：同一子体同一字段出现多来源时只保留最高优先级那条，
# 低优先级取值不再计入该子体的动态筛选属性（也就不会让"颜色"个数虚高）。
SOURCE_PRIORITY: dict[str, int] = {
    "人工确认": 4,
    "模型判定": 3,
    "MCP变体字段": 2,
    "MCP商品详情": 2,
    "商品标题补充": 1,
}


def _collapse_registered_suffixes(rows: list[tuple[dict[str, Any], dict[str, str]]]) -> None:
    """Normalize provider SKU suffixes for reporting without losing raw values.

    Some providers distinguish sibling SKUs as ``Black-a``/``Black-b`` even
    though the business-facing option is the same color.  This is detected
    structurally (a single-letter suffix plus the unsuffixed base or at least
    three siblings), never with a product vocabulary.  ``原始值`` preserves
    the provider value for traceability; ``值`` becomes the display value.
    """
    by_field: dict[str, set[str]] = {}
    for _, attr in rows:
        field = str(attr.get("字段") or "")
        value = str(attr.get("值") or "").strip()
        if field and value:
            by_field.setdefault(field, set()).add(value)
    for _, attr in rows:
        field = str(attr.get("字段") or "")
        value = str(attr.get("值") or "").strip()
        match = re.fullmatch(r"(.+)-([A-Za-z])", value)
        if not field or not match:
            continue
        base = match.group(1).strip()
        values = by_field.get(field, set())
        siblings = [item for item in values if item.startswith(base + "-") and re.fullmatch(r".+-[A-Za-z]", item)]
        if base in values or len(siblings) >= 3:
            attr.setdefault("原始值", value)
            attr["归一值"] = base
            attr["值"] = base


def dedupe_filter_attributes(attributes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """同一子体、同一字段只保留优先级最高的一个取值（保持首次出现的字段顺序）。"""
    best: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for attribute in attributes or []:
        field = str(attribute.get("字段") or "").strip()
        if not field:
            continue
        rank = SOURCE_PRIORITY.get(str(attribute.get("来源") or ""), 0)
        current = best.get(field)
        if current is None:
            best[field] = attribute
            order.append(field)
        elif rank > SOURCE_PRIORITY.get(str(current.get("来源") or ""), 0):
            best[field] = attribute
    return [best[field] for field in order]


def normalize_variant_catalog(summary: list[dict[str, Any]], product_payload: Any) -> dict[str, Any]:
    """Create dataset-driven cross-parent model keys without product-specific rules."""
    descriptors = product_descriptors(product_payload)
    usable: list[tuple[dict[str, Any], VariantSpec]] = []
    for row in summary:
        child = str(row.get("子ASIN") or "").upper()
        if not child or child == "未归属":
            continue
        descriptor = descriptors.get(child, {})
        stored = _spec_from_dict(row.get("识别规格"))
        spec = stored if stored.known_count() else parse_variant_spec(descriptor.get("descriptor", ""))
        row["商品标题"] = row.get("商品标题") or descriptor.get("title", "")
        row["识别规格"] = asdict(spec)
        if row.get("动态筛选属性"):
            row["动态筛选属性"] = _without_product_title_fields(normalize_filter_attributes(row["动态筛选属性"]))
        else:
            row["动态筛选属性"] = _without_product_title_fields(
                dynamic_filter_attributes(spec.raw, source="MCP变体字段") if spec.attribute_pairs else []
            )
        # 跨品类通用：从商品标题里提取所有能识别的属性，补充到动态筛选属性里，不写死字段
        if row.get("商品标题"):
            existing_fields = {item.get("字段") for item in row["动态筛选属性"] if item.get("字段")}
            title_attributes = [
                attr for attr in dynamic_filter_attributes(row["商品标题"], source="商品标题补充")
                if not _is_product_title_field(attr.get("字段"))
            ]
            for attr in title_attributes:
                # 只补充现有属性里没有的字段，不覆盖 MCP 返回的高置信度属性
                if attr.get("字段") and attr["字段"] not in existing_fields:
                    row["动态筛选属性"].append(attr)
                    existing_fields.add(attr["字段"])
        # 同一子体同一字段只留最高优先级取值（避免同一子体出现 Black-p + Black 导致"颜色"个数虚高）
        row["动态筛选属性"] = dedupe_filter_attributes(row["动态筛选属性"])
        usable.append((row, spec))

    parent_count = max(1, len({str(row.get("父体ASIN") or "") for row, _ in usable}))
    variant_count = max(1, len(usable))
    term_parents: dict[str, set[str]] = {}
    term_variants: Counter[str] = Counter()
    for row, spec in usable:
        parent = str(row.get("父体ASIN") or "")
        for term in set(spec.terms):
            if re.fullmatch(r"\d+(?:\.\d+)?(?:/\d+)?", term):
                continue
            term_parents.setdefault(term, set()).add(parent)
            term_variants[term] += 1

    shared_discriminators = {
        term for term, parents in term_parents.items()
        if len(parents) >= min(2, parent_count) and term_variants[term] < variant_count
    }
    key_rows: dict[str, list[dict[str, Any]]] = {}
    for row, spec in usable:
        components = [*sorted(set(spec.measurements)), *sorted(set(spec.attribute_pairs))]
        components.extend(f"term={term}" for term in sorted(set(spec.terms) & shared_discriminators))
        if components:
            key = "|".join(dict.fromkeys(components))
            confidence = "高" if spec.measurements and (spec.attribute_pairs or set(spec.terms) & shared_discriminators) else "中（待确认）"
        else:
            key = f"asin={str(row.get('子ASIN') or '').upper()}"
            confidence = "低（无法跨父体自动匹配）"
        display_components = [component.removeprefix("term=") for component in components]
        display_name = " / ".join(display_components) if display_components else str(row.get("商品标题") or row.get("子ASIN") or key)
        row["标准型号键"] = key
        row["型号显示名"] = display_name
        row["型号匹配置信度"] = confidence
        key_rows.setdefault(key, []).append(row)

    coverage: list[dict[str, Any]] = []
    for key, rows in sorted(key_rows.items()):
        parents = sorted({str(row.get("父体ASIN") or "") for row in rows if row.get("父体ASIN")})
        child_asins = sorted({str(row.get("子ASIN") or "") for row in rows if row.get("子ASIN")})
        status = "共同型号" if len(parents) >= 2 else "单一父体型号"
        for row in rows:
            row["共同父体数量"] = len(parents)
            row["共同型号状态"] = status
        coverage.append({
            "标准型号键": key, "型号显示名": rows[0].get("型号显示名") or key,
            "覆盖父体数量": len(parents), "父体ASIN": parents,
            "子ASIN": child_asins, "状态": status,
            "匹配置信度": "高" if all(row.get("型号匹配置信度") == "高" for row in rows) else "中（待确认）",
        })
    definitions: list[dict[str, Any]] = []
    field_rows: dict[tuple[str, str], list[tuple[dict[str, Any], dict[str, str]]]] = {}
    for row, _ in usable:
        parent_key = str(row.get("父体ASIN") or "").upper()
        for attribute in row.get("动态筛选属性") or []:
            if attribute.get("字段") and attribute.get("值"):
                field_rows.setdefault((parent_key, str(attribute["字段"])), []).append((row, attribute))
    # 只影响展示/覆盖统计；原始供应商值仍保留在属性的“原始值”中。
    _collapse_registered_suffixes([entry for entries in field_rows.values() for entry in entries])
    source_rank = SOURCE_PRIORITY
    # 覆盖率按"同一父体的子体数"算：跨家族（产品 + 竞品）并成一个列表会把两个 listing 的
    # 取值混在一起（曾出现"颜色 39 个、覆盖率 1.0"），所以按父体拆开统计。
    family_rows: Counter[str] = Counter(str(row.get("父体ASIN") or "").upper() for row, _ in usable)
    global_field_values: dict[str, set[str]] = {}
    for (_, field), entries in field_rows.items():
        global_field_values.setdefault(field, set()).update(
            str(attribute.get("值") or "") for _, attribute in entries if attribute.get("值")
        )

    def _origin(entries: list[tuple[dict[str, Any], dict[str, str]]]) -> str:
        """字段来源按优先级展示：人工确认 > 模型判定 > MCP 变体字段 > 商品标题补充。"""
        sources = {str(attribute.get("来源") or "") for _, attribute in entries}
        for name in ("人工确认", "模型判定", "MCP变体字段"):
            if name in sources:
                return name
        return "商品标题补充"

    for (parent, field), entries in field_rows.items():
        # 同一子体同一字段只保留最高优先级来源；低优先级值作为未注册写法，
        # 不能再次计入覆盖率或正式筛选值。
        by_asin: dict[str, tuple[dict[str, Any], dict[str, str]]] = {}
        for row, attribute in entries:
            asin = str(row.get("子ASIN") or row.get("ASIN") or "").upper()
            if not asin:
                continue
            current = by_asin.get(asin)
            rank = source_rank.get(str(attribute.get("来源") or ""), 0)
            current_rank = source_rank.get(str(current[1].get("来源") or ""), 0) if current else -1
            if current is None or rank > current_rank:
                by_asin[asin] = (row, attribute)
        unique_entries = list(by_asin.values())
        parents = {str(row.get("父体ASIN") or "") for row, _ in unique_entries if row.get("父体ASIN")}
        registered = {str(attribute.get("值") or "") for _, attribute in unique_entries if attribute.get("值") and str(attribute.get("来源") or "") != "商品标题补充"}
        observed = {str(attribute.get("值") or "") for _, attribute in entries if attribute.get("值")}
        unregistered = sorted(observed - registered) if registered else []
        values = sorted(registered or observed)
        coverage_ratio = len(unique_entries) / max(1, family_rows.get(parent, 1))
        # 覆盖率仍按父体隔离；但字段是否有筛选价值可跨父体判断。
        # 例如产品与竞品都返回容量值时，容量应标记为可筛选，不能因每个父体
        # 内只有一个值而误判为不可筛选。
        # 可筛选性按整个数据集判断：一个父体只有一个取值并不代表字段不可筛选，
        # 只要同字段在不同 ASIN/父体中存在至少两个规范值，就应允许运营筛选。
        comparable = len(global_field_values.get(field, set())) >= 2
        definitions.append({
            "父体ASIN": parent, "字段": field, "可选值": values, "未注册写法": unregistered,
            "覆盖子体数": len(unique_entries), "覆盖父体数": len(parents),
            "覆盖率": round(min(1.0, coverage_ratio), 4), "用于筛选": comparable,
            "来源": _origin(unique_entries),
        })
    definitions.sort(key=lambda item: (item["父体ASIN"], not item["用于筛选"], item["来源"] not in {"人工确认", "模型判定", "MCP变体字段"}, -item["覆盖子体数"], -item["覆盖率"], item["字段"]))
    return {"子体分类概览": summary, "共同型号覆盖": coverage, "可比属性定义": definitions}


def model_field_inputs(payload: Any) -> tuple[dict[str, VariantSpec], dict[str, list[dict[str, str]]]]:
    """把大模型的字段判定转成"规格 + 可筛选属性"。

    输入形如 ``{"字段": [{"名称": "颜色", "可区分": true, "取值": {"子ASIN": "取值", ...}}]}``，
    字段名与取值全部来自模型输出，本函数不含任何品类/属性词表——只做结构转换，
    这样供应商换字段名或换结构时不需要改代码。
    """
    specs: dict[str, VariantSpec] = {}
    attributes: dict[str, list[dict[str, str]]] = {}
    fields = payload.get("字段") if isinstance(payload, dict) else None
    for item in fields or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("名称") or "").strip()
        values = item.get("取值")
        if not name or not isinstance(values, dict):
            continue
        for asin, value in values.items():
            asin_key = str(asin).upper()
            raw = str(value or "").strip()
            if not raw:
                continue
            specs[asin_key] = _merge_specs(specs.get(asin_key, VariantSpec()), parse_variant_spec(f"{name}: {raw}"))
            attributes.setdefault(asin_key, []).append({
                "字段": name, "值": raw, "来源": "模型判定",
                "置信度": "高" if item.get("可区分") else "中（该字段在各子体间取值相同）",
            })
    return specs, attributes


def route_parent_csvs(
    parent_files: dict[str, Path],
    groups: dict[str, list[str]],
    product_payload: Any,
    output_dir: Path,
    *,
    manual_specs: dict[str, VariantSpec] | None = None,
    manual_attributes: dict[str, list[dict[str, str]]] | None = None,
    model_specs: dict[str, VariantSpec] | None = None,
    model_attributes: dict[str, list[dict[str, str]]] | None = None,
) -> dict[str, Any]:
    """把父体评论唯一归属到子ASIN。

    ``manual_specs`` / ``manual_attributes`` 是运营补充的“人工确认层”（可缺省）；
    ``model_specs`` / ``model_attributes`` 是大模型读供应商变体关系后给出的“模型判定层”（可缺省）。
    优先级：人工 > 模型 > 规则。任何一层都不覆盖供应商原始数据：
    原始识别规格写入 ``原始识别规格``，原始动态筛选属性写入 ``原始动态筛选属性``。
    """
    descriptors = product_descriptors(product_payload)
    manual_specs = {str(k).upper(): v for k, v in (manual_specs or {}).items()}
    manual_attributes = {str(k).upper(): v for k, v in (manual_attributes or {}).items()}
    model_specs = {str(k).upper(): v for k, v in (model_specs or {}).items()}
    model_attributes = {str(k).upper(): v for k, v in (model_attributes or {}).items()}
    output_dir.mkdir(parents=True, exist_ok=True)
    child_rows: dict[str, list[dict[str, str]]] = {}
    parent_only: dict[str, list[dict[str, str]]] = {}
    audit: list[dict[str, Any]] = []
    summary: list[dict[str, Any]] = []
    for parent, input_path in parent_files.items():
        children = [asin.upper() for asin in groups.get(parent, [])]
        specs = {
            asin: (
                _merge_specs(manual_specs[asin], model_specs.get(asin) or parse_variant_spec(descriptors.get(asin, {}).get("descriptor", "")))
                if manual_specs.get(asin)
                else model_specs[asin] if model_specs.get(asin)
                else parse_variant_spec(descriptors.get(asin, {}).get("descriptor", ""))
            )
            for asin in children
        }
        counts: Counter[str] = Counter()
        assigned_variants: dict[str, Counter[str]] = {}
        seen: set[tuple[str, str]] = set()
        with input_path.open("r", newline="", encoding="utf-8-sig") as stream:
            rows = list(csv.DictReader(stream))
        for source_row, row in enumerate(rows, start=2):
            content = str(row.get("内容") or row.get("评论内容") or "").strip()
            review_id = str(row.get("评论ID") or "").strip()
            digest = hashlib.sha256(content.encode("utf-8")).hexdigest() if content else ""
            dedupe_key = ("id", review_id) if review_id else ("hash", digest)
            if dedupe_key in seen:
                counts["duplicate"] += 1
                decision = RouteDecision(parent, None, "duplicate", "父体范围内重复评论", 0, parse_variant_spec(row.get("型号")))
            else:
                seen.add(dedupe_key)
                decision = route_review(parent, row.get("型号"), specs)
                counts[decision.status] += 1
                if decision.assigned_asin:
                    routed = dict(row)
                    routed.update({"ASIN": decision.assigned_asin, "父体ASIN": parent, "子体归属状态": decision.status, "子体归属原因": decision.reason})
                    child_rows.setdefault(decision.assigned_asin, []).append(routed)
                    raw_variant = str(row.get("型号") or "").strip()
                    if raw_variant:
                        assigned_variants.setdefault(decision.assigned_asin, Counter())[raw_variant] += 1
                else:
                    kept = dict(row)
                    kept.update({"ASIN": parent, "父体ASIN": parent, "子体归属状态": decision.status, "子体归属原因": decision.reason})
                    parent_only.setdefault(parent, []).append(kept)
            audit.append({"父体ASIN": parent, "原始行号": source_row, "评论ID": review_id, "内容哈希": digest, "原始型号": row.get("型号") or "", "归属子ASIN": decision.assigned_asin or "", "归属状态": decision.status, "归属原因": decision.reason, "匹配分": decision.score, "评论动态属性": asdict(decision.review_spec)})
        headers = ["ASIN", "评论ID", "评论时间", "星级", "标题", "内容", "型号", "图片链接", "视频链接", "图片数量", "视频数量", "来源", "父体ASIN", "子体归属状态", "子体归属原因"]
        for child in children:
            routed_rows = child_rows.get(child, [])
            representative = assigned_variants.get(child, Counter()).most_common(1)
            mcp_spec = parse_variant_spec(representative[0][0]) if representative else VariantSpec()
            merged_spec = _merge_specs(mcp_spec, specs[child])
            provider_attributes = dynamic_filter_attributes(mcp_spec.raw, source="MCP变体字段") if mcp_spec.raw else []
            manual = _without_product_title_fields(manual_attributes.get(child) or [])
            model = _without_product_title_fields(model_attributes.get(child) or [])
            row = {
                "父体ASIN": parent, "子ASIN": child, "商品标题": descriptors.get(child, {}).get("title", ""),
                "识别规格": asdict(merged_spec), "归属评论数": len(routed_rows),
                "动态筛选属性": _without_product_title_fields(provider_attributes),
            }
            if manual:
                # 人工确认层优先级最高：同名字段以人工值为准，其余供应商字段原样保留。
                manual_fields = {str(item.get("字段") or "") for item in manual}
                row["原始动态筛选属性"] = provider_attributes
                row["原始识别规格"] = asdict(mcp_spec) if mcp_spec.known_count() else (
                    asdict(parse_variant_spec(descriptors.get(child, {}).get("descriptor", "")))
                )
                row["人工确认字段"] = [dict(item) for item in manual]
                row["人工变体补充"] = True
                row["动态筛选属性"] = [
                    *[dict(item) for item in manual],
                    *[dict(item) for item in provider_attributes if str(item.get("字段") or "") not in manual_fields],
                ]
            elif model:
                # 模型判定层：大模型读供应商变体关系给出的可筛选字段，同名字段以模型值为准。
                model_fields = {str(item.get("字段") or "") for item in model}
                row["原始动态筛选属性"] = provider_attributes
                row["原始识别规格"] = asdict(mcp_spec) if mcp_spec.known_count() else (
                    asdict(parse_variant_spec(descriptors.get(child, {}).get("descriptor", "")))
                )
                row["模型判定字段"] = [dict(item) for item in model]
                row["筛选字段来源"] = "模型判定（大模型读供应商变体关系）"
                row["动态筛选属性"] = [
                    *[dict(item) for item in model],
                    *[dict(item) for item in provider_attributes if str(item.get("字段") or "") not in model_fields],
                ]
            summary.append(row)
        for child in children:
            if child in manual_attributes and not any(row.get("子ASIN") == child for row in summary):
                summary.append({
                    "父体ASIN": parent, "子ASIN": child,
                    "商品标题": descriptors.get(child, {}).get("title", ""),
                    "识别规格": asdict(specs.get(child) or VariantSpec()), "归属评论数": 0,
                    "动态筛选属性": _without_product_title_fields(manual_attributes[child]),
                    "人工确认字段": _without_product_title_fields(manual_attributes[child]),
                    "人工变体补充": True,
                })
            elif child in model_attributes and not any(row.get("子ASIN") == child for row in summary):
                summary.append({
                    "父体ASIN": parent, "子ASIN": child,
                    "商品标题": descriptors.get(child, {}).get("title", ""),
                    "识别规格": asdict(specs.get(child) or VariantSpec()), "归属评论数": 0,
                    "动态筛选属性": _without_product_title_fields(model_attributes[child]),
                    "模型判定字段": _without_product_title_fields(model_attributes[child]),
                    "筛选字段来源": "模型判定（大模型读供应商变体关系）",
                })
        kept_rows = parent_only.get(parent, [])
        if kept_rows:
            # 父体 ASIN 可能同时是别的父体的子体：这里只累积不写盘，
            # 否则同一文件名会被后一次写入覆盖，丢掉已归属的子体行。
            child_rows[parent] = [*child_rows.get(parent, []), *kept_rows]
        summary.append({"父体ASIN": parent, "子ASIN": "未归属", "商品标题": "", "识别规格": {}, "归属评论数": sum(counts[key] for key in ("unidentified", "ambiguous", "low_relevance")), "状态统计": dict(counts)})
    for asin, rows in child_rows.items():
        output = output_dir / f"mcp-{asin}.csv"
        with output.open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.DictWriter(stream, fieldnames=headers, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
    normalized = normalize_variant_catalog(summary, product_payload)
    result: dict[str, Any] = {**normalized, "评论子体归属": audit, "输出文件": [str(output_dir / f"mcp-{asin}.csv") for asin in child_rows]}
    # 护栏：父体带 ≥2 个子体却没有任何"可用于筛选"的字段 → 明确告警，绝不静默（供应商换返回形态时能立刻看见）
    multi_child = [parent for parent, members in groups.items() if len([asin for asin in members if asin]) >= 2]
    usable_fields = [item for item in normalized.get("可比属性定义") or [] if item.get("用于筛选")]
    if multi_child and not usable_fields:
        result["变体字段告警"] = {
            "级别": "warning",
            "说明": "父体含多个子体，但没有任何可用于筛选的变体字段（供应商返回形态可能变化，或各子体属性完全相同）",
            "父体": multi_child,
            "建议": "核对供应商变体关系返回；必要时补人工变体覆盖",
        }
    return result

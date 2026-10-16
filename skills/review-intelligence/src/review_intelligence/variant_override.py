"""人工变体覆盖：运营补充 MCP 里缺失或不全的子ASIN变体信息。

设计底线：

* 只追加，不覆盖。人工输入只写入任务目录 ``enrichment/人工变体覆盖.json``；
  西柚 MCP 原始缓存、``ASIN关系.json``、``商品数据.json``、``inputs/mcp-*.csv`` 保持原样。
* 读取时按优先级合成“最终采用字段”：
  人工确认 > 西柚变体字段 > 商品详情 > 标题解析 > 大模型推断。
* 不写死任何品类。本模块只有两类硬事实：
  - 单位词表（长度/重量/容量/计数…），且直接复用 ``variant_routing`` 里已有的
    唯一一张表 ``UNIT_ALIASES`` / ``UNIT_DISPLAY_LABELS``，不新增第二套写法；
  - 供应商变体串的语法，交给既有的 ``parse_variant_spec`` 处理。
  字段名一律来自任务自身口径或大模型解析结果，本模块不预设“形状/长度/直径”等字段，
  也不设颜色、形状、材质之类的取值对照表。识别不了的属性名会原样保留为
  “未命名属性”，由确认环节补名，而不是猜一个。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .variant_routing import (
    UNIT_ALIASES,
    UNIT_DISPLAY_LABELS,
    VariantSpec,
    normalize_filter_attributes,
    parse_variant_spec,
)

MANUAL_SOURCE = "人工确认"
MANUAL_CONFIDENCE = "高"
UNNAMED_FIELD = "未命名属性"
OVERRIDE_FILENAME = "人工变体覆盖.json"
OVERRIDE_VERSION = 1

_ASIN_RE = re.compile(r"\b[A-Z0-9]{10}\b", re.I)
# 属性分隔符：不含 "/"（分数值 1/2 里就有），不含空格（空格要留给“字段 值”）。
_ITEM_SPLIT_RE = re.compile(r"[，,；;、|]+")
# “字段：值”“字段=值”“字段 值”——字段名不含数字，取值必须带点信息量。
_LABEL_VALUE_RE = re.compile(
    r"^(?P<label>[A-Za-z\u4e00-\u9fff][A-Za-z\u4e00-\u9fff /_-]{0,15}?)\s*(?:[:：=]|\s)\s*(?P<value>.+)$"
)
# 数值 + 单位（中英文混写都支持），单位词表来自 variant_routing。
_MEASURE_TEXT_RE = re.compile(r"(\d+(?:\.\d+)?(?:\s*/\s*\d+)?)\s*([A-Za-z\u4e00-\u9fff]{1,4})")
_ZH_UNIT_TO_TOKEN = {label: unit for unit, label in UNIT_DISPLAY_LABELS.items()}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def to_provider_text(value: Any) -> str:
    """把运营写法归一成供应商变体串的写法：16英寸 -> 16 in，10个 -> 10 count。

    只做单位归一（单位词表来自 variant_routing 的唯一事实来源），不改字段名、
    不翻译取值、不猜测品类词汇。
    """
    text = str(value or "").strip()
    if not text:
        return ""

    def _replace(match: re.Match[str]) -> str:
        number, unit_word = match.group(1), match.group(2)
        token = UNIT_ALIASES.get(unit_word.lower()) or _ZH_UNIT_TO_TOKEN.get(unit_word)
        if not token:
            return match.group(0)
        compact = re.sub(r"\s+", "", number)
        return f"{compact} {token}"

    return _MEASURE_TEXT_RE.sub(_replace, text)


def parse_manual_fields(body: str) -> list[dict[str, str]]:
    """把一行自由文本拆成动态字段；不认识的属性名留空字段名而不猜。"""
    fields: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for raw_item in _ITEM_SPLIT_RE.split(str(body or "")):
        item = raw_item.strip().strip("()（）[]【】").strip()
        if not item:
            continue
        name, value = "", item
        match = _LABEL_VALUE_RE.match(item)
        if match and re.search(r"\d|[A-Za-z\u4e00-\u9fff]", match.group("value") or ""):
            candidate = match.group("label").strip(" /_-")
            # 字段名里不能有数字，否则 "1/2英寸"、"24英寸" 会被误判成“字段 值”。
            if candidate and not re.search(r"\d", candidate):
                name, value = candidate, match.group("value").strip()
        if not value:
            continue
        key = (name, to_provider_text(value) or value)
        if key in seen:
            continue
        seen.add(key)
        fields.append({
            "字段": name,
            "值": value,
            "匹配值": to_provider_text(value),
            "来源": MANUAL_SOURCE,
            "置信度": MANUAL_CONFIDENCE,
        })
    return fields


def parse_manual_input(text: str) -> list[dict[str, Any]]:
    """按行解析“ASIN：属性1，属性2 …”，一行一个子ASIN；续行归到上一个 ASIN。"""
    entries: list[dict[str, Any]] = []
    for raw_line in str(text or "").splitlines():
        line = raw_line.strip().lstrip("-*•").strip()
        if not line:
            continue
        # 只把行首的 10 位 token 识别为 ASIN。search() 会把
        # GALVANIZED、DIMENSIONS 这类英文属性值中的 10 个字符误当成 ASIN，
        # 进而把一条输入拆成多个空属性条目。
        match = re.match(r"^(?P<asin>[A-Z0-9]{10})(?=\s|$|[:：=,，-])", line, re.I)
        if not match:
            extra = parse_manual_fields(line)
            if entries and extra:
                entries[-1]["fields"].extend(extra)
            continue
        asin = match.group("asin").upper()
        body = line[match.end():].lstrip(" \t:：=,，-")
        entries.append({"asin": asin, "raw_input": raw_line.strip(), "fields": parse_manual_fields(body)})

    merged: dict[str, dict[str, Any]] = {}
    for entry in entries:
        current = merged.setdefault(entry["asin"], {
            "asin": entry["asin"], "raw_input": entry["raw_input"], "fields": [],
        })
        current["fields"].extend(entry["fields"])
        if entry["raw_input"] not in current["raw_input"]:
            current["raw_input"] = f"{current['raw_input']}\n{entry['raw_input']}".strip()
    result: list[dict[str, Any]] = []
    for entry in merged.values():
        seen: set[tuple[str, str]] = set()
        unique: list[dict[str, str]] = []
        for item in entry["fields"]:
            key = (str(item.get("字段") or ""), str(item.get("匹配值") or item.get("值") or ""))
            if key in seen:
                continue
            seen.add(key)
            unique.append(item)
        result.append({
            **entry,
            "fields": unique,
            "待命名属性": [item["值"] for item in unique if not item.get("字段")],
        })
    return result


def build_spec(fields: Iterable[dict[str, Any]]) -> VariantSpec:
    """人工字段 -> 与供应商变体串同构的匹配签名（交给既有 parse_variant_spec）。"""
    fragments: list[str] = []
    for item in fields or []:
        if not isinstance(item, dict):
            continue
        fragment = str(item.get("匹配值") or "").strip() or to_provider_text(item.get("值"))
        if fragment:
            fragments.append(fragment)
    return parse_variant_spec(" | ".join(fragments))


def build_attributes(fields: Iterable[dict[str, Any]]) -> list[dict[str, str]]:
    """人工字段 -> 动态筛选属性（来源=人工确认，置信度=高），复用既有字段归一。"""
    attributes: list[dict[str, str]] = []
    for item in fields or []:
        if not isinstance(item, dict):
            continue
        value = str(item.get("值") or "").strip()
        if not value:
            continue
        attributes.append({
            "字段": str(item.get("字段") or "").strip() or UNNAMED_FIELD,
            "值": value,
            # 来源/置信度可由条目自带（例如取自任务自带的 MCP 变体关系缓存），缺省才是“人工确认”，
            # 这样每个字段都能回溯到自己的真实出处。
            "来源": str(item.get("来源") or MANUAL_SOURCE),
            "置信度": str(item.get("置信度") or MANUAL_CONFIDENCE),
        })
    return normalize_filter_attributes(attributes)


def merge_catalog_row(row: dict[str, Any], fields: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """在单条子体目录上叠加人工确认层，原始字段与来源全部保留。"""
    merged = dict(row)
    manual = build_attributes(fields)
    if not manual:
        return merged
    original = [dict(item) for item in row.get("动态筛选属性") or [] if isinstance(item, dict)]
    manual_fields = {str(item.get("字段") or "") for item in manual}
    merged["原始动态筛选属性"] = original
    merged["人工确认字段"] = manual
    merged["人工变体补充"] = True
    merged["修改时间"] = utc_now()
    merged["动态筛选属性"] = [
        *manual,
        *[dict(item) for item in original if str(item.get("字段") or "") not in manual_fields],
    ]
    if not merged.get("识别规格"):
        merged["识别规格"] = {
            "raw": " | ".join(f"{item['字段']}: {item['值']}" for item in manual),
            "terms": list(build_spec(fields).terms),
            "measurements": list(build_spec(fields).measurements),
            "attribute_pairs": list(build_spec(fields).attribute_pairs),
        }
    return merged


def merge_group_children(groups: dict[str, list[str]], entries: Iterable[dict[str, Any]]) -> dict[str, list[str]]:
    """把人工补充的子ASIN并入父体分组（只影响读取层，不改 ASIN关系.json）。"""
    merged = {str(parent).upper(): [str(item).upper() for item in children] for parent, children in (groups or {}).items()}
    for entry in entries:
        asin = str(entry.get("asin") or "").upper()
        parent = str(entry.get("parent_asin") or "").upper()
        if not asin or not parent:
            continue
        children = merged.setdefault(parent, [])
        if asin not in children:
            children.append(asin)
    return merged


def build_manual_inputs(entries: Iterable[dict[str, Any]]) -> tuple[dict[str, VariantSpec], dict[str, list[dict[str, str]]]]:
    """返回 (人工规格, 人工动态筛选属性) 两个映射，供 route_parent_csvs 使用。"""
    specs: dict[str, VariantSpec] = {}
    attributes: dict[str, list[dict[str, str]]] = {}
    for entry in entries:
        asin = str(entry.get("asin") or "").upper()
        if not asin:
            continue
        fields = entry.get("fields") or []
        specs[asin] = build_spec(fields)
        attributes[asin] = build_attributes(fields)
    return specs, attributes


def review_variant_samples(rows: Iterable[dict[str, Any]], *, limit: int = 12) -> list[dict[str, Any]]:
    """现有评论型号取值样本：给运营和大模型对齐取值写法用（不预设任何词表）。"""
    counter: dict[str, int] = {}
    for row in rows or []:
        variant = str(row.get("型号") or "").strip()
        if variant:
            counter[variant] = counter.get(variant, 0) + 1
    ranked = sorted(counter.items(), key=lambda item: (-item[1], item[0]))
    return [{"型号": variant, "评论数": count} for variant, count in ranked[:limit]]


@dataclass
class OverrideStore:
    """任务级人工变体覆盖文件（只追加）。"""

    path: Path
    entries: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    def load(cls, path: Path) -> "OverrideStore":
        if not path.is_file():
            return cls(path=path, entries=[])
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return cls(path=path, entries=[])
        entries = payload.get("覆盖") if isinstance(payload, dict) else payload
        return cls(path=path, entries=[item for item in (entries or []) if isinstance(item, dict)])

    def append(self, entries: list[dict[str, Any]]) -> dict[str, Any]:
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        for entry in entries:
            self.entries.append({**entry, "确认时间": stamp, "来源": MANUAL_SOURCE})
        return self.save()

    def save(self) -> dict[str, Any]:
        payload = {
            "版本": OVERRIDE_VERSION,
            "说明": "人工确认层：只追加，不覆盖西柚 MCP 原始数据；读取时优先级最高。",
            "更新时间": utc_now(),
            "覆盖": self.entries,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return payload

    def merged_fields(self, asin: str) -> list[dict[str, Any]]:
        """同一 ASIN 历次人工字段按字段名合并，后写的覆盖先写的。"""
        target = str(asin or "").upper()
        fields: dict[str, dict[str, Any]] = {}
        for entry in self.entries:
            if str(entry.get("asin") or "").upper() != target:
                continue
            for item in entry.get("fields") or []:
                if isinstance(item, dict):
                    fields[str(item.get("字段") or UNNAMED_FIELD)] = dict(item)
        return list(fields.values())

    def as_inputs(self) -> list[dict[str, Any]]:
        """按 ASIN 汇成 route_parent_csvs 需要的人工层输入。"""
        result: list[dict[str, Any]] = []
        parents: dict[str, str] = {}
        for entry in self.entries:
            asin = str(entry.get("asin") or "").upper()
            if asin and not parents.get(asin):
                parents[asin] = str(entry.get("parent_asin") or "").upper()
        for asin, parent in parents.items():
            result.append({
                "asin": asin,
                "parent_asin": parent,
                "fields": self.merged_fields(asin),
                "raw_input": "\n".join(
                    str(item.get("raw_input") or "")
                    for item in self.entries
                    if str(item.get("asin") or "").upper() == asin
                ).strip(),
            })
        return result

    def public(self) -> dict[str, Any]:
        return {
            "文件": self.path.name,
            "覆盖条数": len(self.entries),
            "覆盖子ASIN": sorted({str(item.get("asin") or "") for item in self.entries if item.get("asin")}),
            "条目": self.entries,
        }

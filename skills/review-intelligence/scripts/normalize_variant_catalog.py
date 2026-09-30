from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from review_intelligence.internal_llm import OllamaChatTransport, OpenAICompatibleTransport  # noqa: E402
from review_intelligence.variant_routing import (  # noqa: E402
    VariantSpec, _merge_specs, _spec_from_dict, apply_facet_schema, facet_field_samples,
    normalize_variant_catalog, normalize_filter_attributes, product_titles, review_variant_attributes, validate_facet_schema,
)


def _update_attribute_catalog(path: Path, category_key: str, rows: list[dict]) -> None:
    """Merge field definitions only; never persist observed attribute values."""
    if not category_key:
        return
    catalog = {}
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            catalog = loaded if isinstance(loaded, dict) else {}
        except (OSError, json.JSONDecodeError):
            catalog = {}
    fields = catalog.setdefault(category_key, {})
    for row in rows:
        for item in row.get("动态筛选属性") or []:
            name = str(item.get("字段") or "").strip()
            if not name:
                continue
            entry = fields.setdefault(name, {"来源": set(), "状态": "candidate"})
            entry["来源"] = sorted(set(entry.get("来源") or []) | {str(item.get("来源") or "未知")})
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(catalog, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _merge_market_conditions(rows: list[dict], conditions_path: Path) -> None:
    """Attach market target attributes for display without treating them as review evidence."""
    if not conditions_path.is_file():
        return
    try:
        payload = json.loads(conditions_path.read_text(encoding="utf-8"))
        targets = payload.get("targets") or {}
    except (OSError, json.JSONDecodeError):
        return
    excluded = {"细分市场", "品牌", "窗口销售额(USD)", "is_product", "asin"}
    for row in rows:
        asin = str(row.get("子ASIN") or row.get("ASIN") or "").upper()
        target = targets.get(asin) or {}
        attrs = target.get("attributes") if isinstance(target, dict) else {}
        if not isinstance(attrs, dict):
            continue
        current = normalize_filter_attributes(row.get("动态筛选属性"))
        keys = {(str(item.get("字段")), str(item.get("值"))) for item in current}
        for field, value in attrs.items():
            if field in excluded or value in (None, ""):
                continue
            item = {"字段": str(field), "值": str(value), "来源": "市场调研条件", "置信度": "高"}
            normalized = normalize_filter_attributes([item])
            for candidate in normalized:
                key = (str(candidate.get("字段")), str(candidate.get("值")))
                if key not in keys:
                    current.append(candidate)
                    keys.add(key)
        row["动态筛选属性"] = current
        row["市场目标属性来源"] = "市场调研条件"


def _response_object(response: dict) -> dict:
    candidates = []
    try:
        message = response["choices"][0]["message"]
        candidates.extend([message.get("content"), message.get("reasoning_content")])
    except (KeyError, IndexError, TypeError):
        pass
    candidates.extend([response.get("output_text"), response.get("content")])
    for candidate in candidates:
        if isinstance(candidate, dict):
            return candidate
        if not isinstance(candidate, str) or not candidate.strip():
            continue
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", candidate.strip(), flags=re.I)
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            start, end = text.find("{"), text.rfind("}")
            if start < 0 or end <= start:
                continue
            try:
                parsed = json.loads(text[start:end + 1])
            except json.JSONDecodeError:
                continue
        if isinstance(parsed, dict):
            return parsed
    raise ValueError("attribute model returned invalid JSON")


def _discover_schema(samples: list[dict], titles: list[str], args: argparse.Namespace) -> dict[str, str]:
    transport = OllamaChatTransport(args.endpoint) if args.transport == "ollama" else OpenAICompatibleTransport(
        args.endpoint, api_key=os.getenv(args.api_key_env) if args.api_key_env else None,
    )
    source_fields = {str(item["source_field"]) for item in samples}
    schema = {
        "type": "object", "properties": {"fields": {"type": "array", "items": {
            "type": "object", "properties": {
                "source_field": {"type": "string", "enum": sorted(source_fields)},
                "canonical_zh": {"type": "string", "minLength": 1, "maxLength": 12},
            }, "required": ["source_field", "canonical_zh"], "additionalProperties": False,
        }}}, "required": ["fields"], "additionalProperties": False,
    }
    prompt = {
        "task": "仅根据本次商品数据，为每个源属性字段确定简洁、统一的中文业务名称。不得创建、删除或改写属性值。相同语义可使用相同中文名。无法确定时保留源字段的中文直译。",
        "rules": ["每个source_field必须且只能出现一次", "只输出JSON", "禁止补充源数据不存在的产品事实"],
        "product_title_samples": titles[:12], "attribute_samples": samples,
    }
    request = {
        "model": args.model, "temperature": 0, "max_tokens": 1800,
        "messages": [{"role": "system", "content": "你是跨境电商商品属性架构师，只做字段命名，不做评论分析。"}, {"role": "user", "content": json.dumps(prompt, ensure_ascii=False)}],
        "response_format": {"type": "json_object"}, "json_schema": schema,
    }
    last_error: Exception | None = None
    for _ in range(2):
        try:
            return validate_facet_schema(_response_object(transport(request, args.timeout_seconds)), source_fields)
        except Exception as exc:  # fallback is intentional: attribute naming must not stop the review task
            last_error = exc
    raise ValueError(str(last_error or "attribute schema discovery failed"))


def main() -> int:
    parser = argparse.ArgumentParser(description="Normalize child variants into cross-parent model keys")
    parser.add_argument("--routing", required=True)
    parser.add_argument("--products", required=True)
    parser.add_argument("--endpoint")
    parser.add_argument("--model")
    parser.add_argument("--transport", choices=["ollama", "openai-compatible"], default="ollama")
    parser.add_argument("--api-key-env", default="")
    parser.add_argument("--timeout-seconds", type=float, default=90)
    parser.add_argument("--inputs-dir", default="", help="inputs 目录：没有变体关系的 ASIN 用评论原始型号字段补可筛选属性")
    parser.add_argument("--category-key", default="", help="品类/市场键，仅用于复用属性字段定义")
    parser.add_argument("--attribute-catalog", default="", help="共享属性字段目录 JSON；只保存字段定义，不保存属性值")
    parser.add_argument("--conditions", default="", help="市场调研细分目标条件 JSON，仅用于展示目标属性")
    args = parser.parse_args()
    routing_path = Path(args.routing)
    routing = json.loads(routing_path.read_text(encoding="utf-8"))
    products = json.loads(Path(args.products).read_text(encoding="utf-8"))
    rows = routing.get("子体分类概览", [])
    review_filled = 0
    inputs_dir = Path(args.inputs_dir) if args.inputs_dir else None
    if inputs_dir and inputs_dir.is_dir():
        # 直连子体的概览行只记了归属数量，属性曾完全依赖商品标题；provider 的评论里
        # 本来就带着每条评论的型号串，这里用同一套抽取函数补成可筛选属性。
        for row in rows:
            existing = row.get("动态筛选属性") or []
            # provider 评论型号优先于商品标题推测；标题补充里没被覆盖的字段保留。
            if existing and not all(str(item.get("来源") or "") == "商品标题补充" for item in existing):
                continue
            child = str(row.get("子ASIN") or "").strip().upper()
            source_csv = inputs_dir / f"mcp-{child}.csv"
            if not child or not source_csv.is_file():
                continue
            with source_csv.open("r", newline="", encoding="utf-8-sig") as stream:
                review_rows = list(csv.DictReader(stream))
            spec, attributes = review_variant_attributes(review_rows)
            if not attributes:
                continue
            if existing:
                covered = {str(item.get("字段")) for item in attributes}
                attributes = attributes + [item for item in existing if str(item.get("字段")) not in covered]
                spec = _merge_specs(VariantSpec(**spec), _spec_from_dict(row.get("识别规格")))
                row["识别规格"] = asdict(spec)
            else:
                row["识别规格"] = spec
            row["动态筛选属性"] = attributes
            row["属性来源"] = "评论型号字段"
            row["属性置信度"] = "高"
            review_filled += 1
    normalized = normalize_variant_catalog(rows, products)
    samples = facet_field_samples(normalized["子体分类概览"])
    schema_state = {"status": "deterministic_fallback", "model": args.model or "未调用", "source_fields": len(samples), "review_variant_filled": review_filled}
    if args.endpoint and args.model and samples:
        try:
            mapping = _discover_schema(samples, list(product_titles(products).values()), args)
            apply_facet_schema(normalized["子体分类概览"], mapping)
            normalized = normalize_variant_catalog(normalized["子体分类概览"], products)
            schema_state = {"status": "model_validated", "model": args.model, "mapping": mapping, "source_fields": len(samples)}
        except Exception as exc:
            schema_state["reason"] = exc.__class__.__name__
    normalized["动态属性架构"] = schema_state
    if args.conditions:
        _merge_market_conditions(normalized["子体分类概览"], Path(args.conditions))
    if args.category_key and args.attribute_catalog:
        _update_attribute_catalog(Path(args.attribute_catalog), args.category_key, normalized["子体分类概览"])
    routing.update(normalized)
    routing_path.write_text(json.dumps(routing, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

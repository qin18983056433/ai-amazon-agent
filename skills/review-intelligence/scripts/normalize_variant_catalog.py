from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from review_intelligence.internal_llm import OllamaChatTransport, OpenAICompatibleTransport  # noqa: E402
from review_intelligence.variant_routing import (  # noqa: E402
    apply_facet_schema, facet_field_samples, normalize_variant_catalog, product_titles, validate_facet_schema,
)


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
    args = parser.parse_args()
    routing_path = Path(args.routing)
    routing = json.loads(routing_path.read_text(encoding="utf-8"))
    products = json.loads(Path(args.products).read_text(encoding="utf-8"))
    normalized = normalize_variant_catalog(routing.get("子体分类概览", []), products)
    samples = facet_field_samples(normalized["子体分类概览"])
    schema_state = {"status": "deterministic_fallback", "model": args.model or "未调用", "source_fields": len(samples)}
    if args.endpoint and args.model and samples:
        try:
            mapping = _discover_schema(samples, list(product_titles(products).values()), args)
            apply_facet_schema(normalized["子体分类概览"], mapping)
            normalized = normalize_variant_catalog(normalized["子体分类概览"], products)
            schema_state = {"status": "model_validated", "model": args.model, "mapping": mapping, "source_fields": len(samples)}
        except Exception as exc:
            schema_state["reason"] = exc.__class__.__name__
    normalized["动态属性架构"] = schema_state
    routing.update(normalized)
    routing_path.write_text(json.dumps(routing, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

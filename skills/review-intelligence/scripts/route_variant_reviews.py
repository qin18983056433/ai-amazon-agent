from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from review_intelligence.variant_override import (  # noqa: E402
    OverrideStore,
    build_manual_inputs,
    merge_group_children,
)
from review_intelligence.variant_routing import model_field_inputs, route_parent_csvs  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Route parent-ASIN review rows to one child ASIN")
    parser.add_argument("--parent-input", action="append", required=True, help="PARENT_ASIN=csv_path")
    parser.add_argument("--relations", required=True)
    parser.add_argument("--products", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument(
        "--manual-override",
        default="",
        help="人工确认层（人工变体覆盖.json）：只增补匹配能力与可筛选字段，不覆盖供应商原始数据",
    )
    parser.add_argument(
        "--model-fields",
        default="",
        help="模型判定层（变体字段_模型.json）：大模型读供应商变体关系后给出的字段判定，优先级低于人工层",
    )
    args = parser.parse_args()
    parent_files = {}
    for value in args.parent_input:
        parent, separator, filename = value.partition("=")
        if not separator:
            parser.error("--parent-input must be PARENT_ASIN=csv_path")
        parent_files[parent.upper()] = Path(filename)
    relations = json.loads(Path(args.relations).read_text(encoding="utf-8"))
    products = json.loads(Path(args.products).read_text(encoding="utf-8"))
    groups = relations.get("groups", {})
    manual_specs = None
    manual_attributes = None
    model_specs = None
    model_attributes = None
    if args.manual_override:
        store = OverrideStore.load(Path(args.manual_override))
        if store.entries:
            # 人工层只影响读取：补充的字段提高匹配能力，补充的 ASIN 并入父体分组，
            # 供应商原始关系/商品数据一律不改。
            groups = merge_group_children(groups, store.entries)
            manual_specs, manual_attributes = build_manual_inputs(store.entries)
    if args.model_fields:
        # 模型层：字段名与取值全部来自大模型读供应商变体关系后的输出，不写死任何品类/属性词
        model_specs, model_attributes = model_field_inputs(json.loads(Path(args.model_fields).read_text(encoding="utf-8")))
    result = route_parent_csvs(
        parent_files, groups, products, Path(args.output_dir),
        manual_specs=manual_specs, manual_attributes=manual_attributes,
        model_specs=model_specs, model_attributes=model_attributes,
    )
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

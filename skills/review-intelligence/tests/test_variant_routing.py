from __future__ import annotations

import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from review_intelligence.variant_routing import apply_facet_schema, dynamic_filter_attributes, facet_field_samples, normalize_filter_attributes, normalize_variant_catalog, parse_variant_spec, route_parent_csvs, route_review, validate_facet_schema


def test_spec_parser_uses_raw_provider_variant_without_product_specific_fields():
    spec = parse_variant_spec('Size: 12"x5/16"-16pcs | Color: J Shape-Black')
    assert {"12:in", "5/16:in", "16:count"}.issubset(spec.measurements)
    assert {"j", "shape", "black"}.issubset(spec.terms)


def test_routing_assigns_one_child_and_refuses_ties():
    children = {
        "B000000001": parse_variant_spec('12 inch 16-Pack J Hook Black'),
        "B000000002": parse_variant_spec('16 inch 16-Pack Straight Black'),
    }
    decision = route_review("B000000099", '12" 16pcs J Shape Black', children)
    assert decision.assigned_asin == "B000000001"
    assert decision.status == "exact"
    tied = route_review("B000000099", "Black", children)
    assert tied.assigned_asin is None
    assert tied.status == "ambiguous"


def test_dynamic_attributes_work_for_unrelated_product_category():
    children = {
        "B000000001": parse_variant_spec("Size: Large | Material: Cotton | Color: Blue"),
        "B000000002": parse_variant_spec("Size: Small | Material: Polyester | Color: Red"),
    }
    decision = route_review("B000000099", "Size: Small | Material: Polyester | Color: Red", children)
    assert decision.assigned_asin == "B000000002"


def test_provider_fields_become_product_agnostic_combination_filters():
    attributes = dynamic_filter_attributes('Size: J-16"x3/8"-24pcs | Color: J Shape-Black')
    pairs = {(row["字段"], row["值"]) for row in attributes}
    assert ("尺寸1", "16英寸") in pairs
    assert ("尺寸2", "3/8英寸") in pairs
    assert ("包装数量", "24件") in pairs
    assert ("形状", "J型") in pairs
    assert ("颜色", "Black") in pairs
    assert all(value.lower() != "x" for _, value in pairs)
    assert all(row["来源"] == "MCP变体字段" for row in attributes)


def test_title_shape_pattern_recognizes_letters_without_product_specific_list():
    for text, expected in [
        ("12 Inch J Hook Ground Stakes", "J型"),
        ("10 Inch U-Shaped Garden Staples", "U型"),
    ]:
        attrs = dynamic_filter_attributes(text)
        assert ("形状", expected) in {(item["字段"], item["值"]) for item in attrs}


def test_provider_fields_work_for_non_nail_products_without_fixed_schema():
    attributes = dynamic_filter_attributes("Size: Large | Material: Cotton | Color: Blue")
    assert {(row["字段"], row["值"]) for row in attributes} == {
        ("尺寸", "Large"), ("材质", "Cotton"), ("颜色", "Blue")
    }


def test_dynamic_filter_attributes_support_capacity_flavor_and_pack_count():
    attributes = dynamic_filter_attributes("Capacity: 500ml | Flavor: Lemon | Count: 12 Pack")
    assert {(row["字段"], row["值"]) for row in attributes} == {
        ("容量", "500毫升"), ("口味", "Lemon"), ("包装数量", "12件")
    }


def test_old_task_attribute_schema_is_upgraded_without_product_specific_values():
    attributes = normalize_filter_attributes([
        {"字段": "尺寸(in)1", "值": "16 in", "来源": "MCP变体字段"},
        {"字段": "尺寸(in)2", "值": "3/8 in", "来源": "MCP变体字段"},
        {"字段": "数量", "值": "24 count", "来源": "MCP变体字段"},
        {"字段": "Size·选项1", "值": "J", "来源": "MCP变体字段"},
        {"字段": "Size·选项2", "值": "x", "来源": "MCP变体字段"},
        {"字段": "Color·选项1", "值": "J", "来源": "MCP变体字段"},
        {"字段": "Color·选项2", "值": "Black", "来源": "MCP变体字段"},
    ])
    assert {(row["字段"], row["值"]) for row in attributes} == {
        ("尺寸1", "16英寸"), ("尺寸2", "3/8英寸"), ("包装数量", "24件"),
        ("形状", "J型"), ("颜色", "Black"),
    }


def test_compound_color_value_is_split_without_mixing_size_and_pack_count():
    attributes = normalize_filter_attributes([
        {"字段": "颜色", "值": "Black-8pcs-12inch", "来源": "模型判定", "置信度": "高"},
    ])
    pairs = {(row["字段"], row["值"]) for row in attributes}
    assert ("颜色", "Black") in pairs
    assert ("包装数量", "8件") in pairs
    assert ("尺寸", "12英寸") in pairs
    assert all("8pcs" not in row["值"] and "12inch" not in row["值"] for row in attributes)


def test_pack_only_value_does_not_remain_as_color():
    for value in ("3 Pack", "3件"):
        attributes = normalize_filter_attributes([
            {"字段": "颜色", "值": value, "来源": "模型判定", "置信度": "高"},
        ])
        assert [(row["字段"], row["值"]) for row in attributes] == [("包装数量", "3件")]


def test_style_compound_value_keeps_style_after_measurements_are_removed():
    attributes = normalize_filter_attributes([
        {"字段": "Style", "值": "8Pcs 8in Tent Stakes and Hammer", "来源": "模型判定", "置信度": "高"},
    ])
    pairs = {(row["字段"], row["值"]) for row in attributes}
    assert ("包装数量", "8件") in pairs
    assert ("尺寸", "8英寸") in pairs
    assert ("款式", "Tent Stakes and Hammer") in pairs


def test_model_facet_schema_can_only_rename_all_observed_fields():
    summary = [{"动态筛选属性": [
        {"字段": "尺寸1", "值": "16英寸"}, {"字段": "尺寸2", "值": "3/8英寸"},
    ]}]
    samples = facet_field_samples(summary)
    assert {item["source_field"] for item in samples} == {"尺寸1", "尺寸2"}
    mapping = validate_facet_schema({"fields": [
        {"source_field": "尺寸1", "canonical_zh": "长度"},
        {"source_field": "尺寸2", "canonical_zh": "直径"},
    ]}, {"尺寸1", "尺寸2"})
    apply_facet_schema(summary, mapping)
    assert [(item["字段"], item["值"]) for item in summary[0]["动态筛选属性"]] == [("长度", "16英寸"), ("直径", "3/8英寸")]


def test_model_facet_schema_rejects_created_or_missing_fields():
    with __import__("pytest").raises(ValueError):
        validate_facet_schema({"fields": [{"source_field": "模型虚构字段", "canonical_zh": "长度"}]}, {"尺寸1"})


def test_cross_parent_catalog_groups_equivalent_model_wording():
    summary = [
        {"父体ASIN": "B000000090", "子ASIN": "B000000001", "识别规格": {}},
        {"父体ASIN": "B000000099", "子ASIN": "B000000002", "识别规格": {}},
        {"父体ASIN": "B000000099", "子ASIN": "B000000003", "识别规格": {}},
    ]
    products = {"data": {"entities": [
        {"asin": "B000000001", "title": 'J Shape 12 Inch 16 Pack'},
        {"asin": "B000000002", "title": '12\" J Hook 16PCS'},
        {"asin": "B000000003", "title": '18 Inch J Hook 16 Count'},
    ]}}
    result = normalize_variant_catalog(summary, products)
    rows = result["子体分类概览"]
    assert rows[0]["标准型号键"] == rows[1]["标准型号键"]
    assert rows[0]["标准型号键"] != rows[2]["标准型号键"]
    common = [row for row in result["共同型号覆盖"] if row["状态"] == "共同型号"]
    assert len(common) == 1
    assert common[0]["覆盖父体数量"] == 2


def test_catalog_emits_only_dataset_supported_filter_definitions():
    summary = [
        {"父体ASIN": "B000000090", "子ASIN": "B000000001", "识别规格": {}, "动态筛选属性": [
            {"字段": "尺寸(ml)1", "值": "500 ml", "来源": "MCP变体字段", "置信度": "高"},
            {"字段": "Color·选项", "值": "Blue", "来源": "MCP变体字段", "置信度": "高"},
        ]},
        {"父体ASIN": "B000000099", "子ASIN": "B000000002", "识别规格": {}, "动态筛选属性": [
            {"字段": "尺寸(ml)1", "值": "750 ml", "来源": "MCP变体字段", "置信度": "高"},
            {"字段": "Color·选项", "值": "Blue", "来源": "MCP变体字段", "置信度": "高"},
        ]},
    ]
    products = {"data": {"entities": [
        {"asin": "B000000001", "title": "Bottle A"}, {"asin": "B000000002", "title": "Bottle B"},
    ]}}
    definitions = normalize_variant_catalog(summary, products)["可比属性定义"]
    capacity = next(row for row in definitions if row["字段"] == "容量")
    color = next(row for row in definitions if row["字段"] == "颜色")
    assert capacity["用于筛选"] is True
    assert color["用于筛选"] is False  # only one distinct value, so it cannot narrow the task


def test_cross_parent_catalog_refuses_unstructured_unknown_models():
    summary = [
        {"父体ASIN": "B000000090", "子ASIN": "B000000001", "识别规格": {}},
        {"父体ASIN": "B000000099", "子ASIN": "B000000002", "识别规格": {}},
    ]
    products = {"data": {"entities": [
        {"asin": "B000000001", "title": "Brand Alpha Product"},
        {"asin": "B000000002", "title": "Brand Beta Product"},
    ]}}
    rows = normalize_variant_catalog(summary, products)["子体分类概览"]
    assert rows[0]["标准型号键"] != rows[1]["标准型号键"]
    assert all(row["型号匹配置信度"].startswith("低") for row in rows)


def test_parent_reviews_are_deduplicated_before_child_routing(tmp_path):
    source = tmp_path / "parent.csv"
    headers = ["ASIN", "评论ID", "评论时间", "星级", "标题", "内容", "型号", "来源"]
    rows = [
        ["B000000099", "R1", "2026-01-01", "5", "", "same", 'Size: 12"-16pcs | Style: J Shape Black', "mcp"],
        ["B000000099", "R1", "2026-01-01", "5", "", "same", 'Size: 12"-16pcs | Style: J Shape Black', "mcp"],
        ["B000000099", "R2", "2026-01-02", "4", "", "other", 'Size: 16"-16pcs | Style: Straight Black', "mcp"],
        ["B000000099", "R3", "2026-01-03", "4", "", "unknown", "", "mcp"],
    ]
    with source.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.writer(stream); writer.writerow(headers); writer.writerows(rows)
    payload = {"data": {"entities": [
        {"asin": "B000000001", "title": "12 inch 16-Pack J Hook Black"},
        {"asin": "B000000002", "title": "16 inch 16-Pack Straight Black"},
    ]}}
    result = route_parent_csvs({"B000000099": source}, {"B000000099": ["B000000001", "B000000002"]}, payload, tmp_path / "out")
    with (tmp_path / "out" / "mcp-B000000001.csv").open(encoding="utf-8-sig") as stream:
        assert len(list(csv.DictReader(stream))) == 1
    with (tmp_path / "out" / "mcp-B000000002.csv").open(encoding="utf-8-sig") as stream:
        assert len(list(csv.DictReader(stream))) == 1
    statuses = [row["归属状态"] for row in result["评论子体归属"]]
    assert statuses == ["exact", "duplicate", "exact", "unidentified"]
    first = next(row for row in result["子体分类概览"] if row["子ASIN"] == "B000000001")
    assert first["动态筛选属性"]
    assert any(item["来源"] == "MCP变体字段" for item in first["动态筛选属性"])
    assert "可比属性定义" in result

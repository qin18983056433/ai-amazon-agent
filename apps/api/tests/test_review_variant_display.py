from __future__ import annotations

import sys
from pathlib import Path

from app.services import review_intelligence_jobs as jobs


SKILL_SRC = Path(__file__).resolve().parents[3] / "skills" / "review-intelligence" / "src"
if str(SKILL_SRC) not in sys.path:
    sys.path.insert(0, str(SKILL_SRC))


def test_flatten_variant_relation_builds_asin_attribute_matrix():
    payload = {
        "data": {
            "parentAsin": "B000000000",
            "childAsins": ["B000000001", "B000000002"],
            "variationDimensions": [
                {"dimension": "Color", "options": ["Black-8pcs-12inch", "3 Pack"]},
            ],
            "variationDistribution": [
                {
                    "asin": "B000000001",
                    "attributes": [{"dimension": "Color", "value": "Black-8pcs-12inch"}],
                },
                {
                    "asin": "B000000002",
                    "attributes": [{"dimension": "Color", "value": "3 Pack"}],
                },
            ],
        }
    }
    rows, dimensions = jobs._flatten_variant_relation(
        payload,
        "B000000000",
        {"B000000001": "Black tent stakes", "B000000002": "Pack of 3"},
        {"B000000001": ["Color: Black-8pcs-12inch"]},
    )
    assert dimensions == [{"维度": "Color", "可选值": ["Black-8pcs-12inch", "3 Pack"]}]
    by_asin = {row["子ASIN"]: row for row in rows}
    assert by_asin["B000000001"]["商品标题"] == "Black tent stakes"
    assert by_asin["B000000001"]["变体属性"] == [
        {"维度": "Color", "原始值": "Black-8pcs-12inch"},
    ]
    assert by_asin["B000000001"]["评论型号样例"] == ["Color: Black-8pcs-12inch"]
    assert by_asin["B000000002"]["变体属性"] == [
        {"维度": "Color", "原始值": "3 Pack"},
    ]


def test_display_fields_are_split_and_aliases_are_aligned():
    fields = jobs._normalize_display_field_rows([
        {"名称": "Color", "取值": {"B000000001": "Black-8pcs-12inch"}},
        {"名称": "Style", "取值": {"B000000001": "Tent Stakes and Hammer"}},
        {"名称": "3 Pack", "取值": {"B000000002": "3 Pack"}},
    ])
    by_name = {field["名称"]: field["取值"] for field in fields}
    assert by_name["颜色"]["B000000001"] == "Black"
    assert by_name["包装数量"]["B000000001"] == "8件"
    assert by_name["尺寸"]["B000000001"] == "12英寸"
    assert by_name["款式"]["B000000001"] == "Tent Stakes and Hammer"


def test_raw_variant_display_fallback_keeps_distribution_and_title_fields():
    payload = {
        "data": {
            "parentAsin": "B000000000",
            "childAsins": ["B000000001", "B000000002"],
            "variationDistribution": [
                {
                    "asin": "B000000001",
                    "attributes": [
                        {"dimension": "SetName", "value": "8Pcs Stakes"},
                        {"dimension": "NumberOfItems", "value": "8"},
                    ],
                },
                {
                    "asin": "B000000002",
                    "attributes": [
                        {"dimension": "SetName", "value": "8Pcs Stakes + Hammer"},
                        {"dimension": "NumberOfItems", "value": "8"},
                    ],
                },
            ],
        }
    }
    fields = jobs._raw_variant_display_fields(
        payload,
        {
            "B000000001": "Tent Stakes Heavy Duty 8 inch",
            "B000000002": "Tent Stakes Heavy Duty 8 inch with Hammer",
        },
    )
    by_name = {field["名称"]: field["取值"] for field in fields}
    assert by_name["包装数量"] == {"B000000001": "8件", "B000000002": "8件"}
    assert by_name["尺寸"] == {"B000000001": "8英寸", "B000000002": "8英寸"}
    assert by_name["款式"] == {
        "B000000001": "Stakes",
        "B000000002": "Stakes + Hammer",
    }

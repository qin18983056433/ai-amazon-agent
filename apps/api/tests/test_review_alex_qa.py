from __future__ import annotations

from app.services.review_intelligence_jobs import (
    _aggregate_alex_insights,
    _alex_dynamic_scope,
    _alex_candidate_labels,
    _apply_alex_scope_mode,
    _alex_label_catalog,
    _chat_context,
    _chat_retrieval_limits,
    _enrich_alex_scope,
    _model_json_object,
    _model_message_text,
    _alex_classification_items,
    _alex_delimited_items,
    _request_alex_classification,
    _model_stream_text,
    _restrict_alex_records_to_asins,
    _select_variant_rows,
    _write_rufus_alex_workbook,
    parse_alex_qa_text,
)
import json
import app.services.review_intelligence_jobs as review_jobs


def test_chat_retrieval_limits_are_dynamic():
    assert _chat_retrieval_limits("主要痛点是什么") == (5, 14000)
    assert _chat_retrieval_limits("是否容易弯曲", has_specific_matches=True) == (6, 16000)
    assert _chat_retrieval_limits("产品和竞品有什么差异") == (10, 22000)
    assert _chat_retrieval_limits("列出所有型号的完整清单") == (20, 28000)


def _report() -> dict:
    return {
        "子体分类概览": [
            {
                "父体ASIN": "PARENT0001",
                "子ASIN": "CHILD00001",
                "型号显示名": "红色 12英寸",
                "动态筛选属性": [{"字段": "颜色", "值": "红色"}, {"字段": "尺寸", "值": "12英寸"}],
            },
            {
                "父体ASIN": "PARENT0001",
                "子ASIN": "CHILD00002",
                "型号显示名": "黑色 16英寸",
                "动态筛选属性": [{"字段": "颜色", "值": "黑色"}, {"字段": "尺寸", "值": "16英寸"}],
            },
        ],
        "aggregates": [
            {
                "asin": "CHILD00001", "type": "pain_point", "canonical_zh": "容易弯曲",
                "mention_count": 7, "evidence_review_keys": ["R001", "R002"],
            },
            {
                "asin": "CHILD00002", "type": "pain_point", "canonical_zh": "容易弯曲",
                "mention_count": 20, "evidence_review_keys": ["R003"],
            },
        ],
    }


def test_alex_chat_text_is_parsed_without_losing_questions():
    records = parse_alex_qa_text("Q: 是否容易弯曲？\nA: 在硬土中需要注意。\nQ: 有红色吗？\nA: 有。")
    assert [item["question"] for item in records] == ["是否容易弯曲？", "有红色吗？"]
    assert records[0]["answer"] == "在硬土中需要注意。"


def test_pasted_material_extracts_one_explicit_asin_but_not_ambiguous_asins():
    one = parse_alex_qa_text("Q: B012345678 会弯吗？\nA: 需要结合评论验证。")
    assert one[0]["asin"] == "B012345678"
    many = parse_alex_qa_text("Q: 对比 B012345678 和 B087654321\nA: 请比较。")
    assert "asin" not in many[0]


def test_plain_copied_conversation_without_headers_is_preserved_as_material():
    text = """我这个产品用户在购买之前最担心什么
基于用户评价和产品特性，客户主要担心耐用性和防腐蚀性能。
1. 咸水环境能否长期使用
2. 是否包含固定夹子"""
    records = parse_alex_qa_text(text)
    assert len(records) == 1
    assert records[0]["material_type"] == "plain_material"
    assert records[0]["answer"] == text
    assert records[0]["evidence_status"] == "外部材料待评论交叉验证"


def test_variant_search_uses_dynamic_values_without_product_specific_rules():
    catalog = [
        {"子ASIN": "MATCH00001", "型号显示名": 'size=j-16"x3/8" color=jshape-black', "动态筛选属性": [{"字段": "Size", "值": "J"}, {"字段": "Color", "值": "Black"}, {"字段": "尺寸", "值": "16 in"}]},
        {"子ASIN": "WRONG00001", "型号显示名": 'size=i-16"x3/8" color=ishape-black', "动态筛选属性": [{"字段": "Size", "值": "I"}, {"字段": "Color", "值": "Black"}, {"字段": "尺寸", "值": "16 in"}]},
        {"子ASIN": "WRONG00002", "型号显示名": 'size=j-16"x3/8" color=jshape-silver', "动态筛选属性": [{"字段": "Size", "值": "J"}, {"字段": "Color", "值": "Silver"}, {"字段": "尺寸", "值": "16 in"}]},
        {"子ASIN": "WRONG00003", "型号显示名": 'size=j-12"x5/16" color=jshape-black', "动态筛选属性": [{"字段": "Size", "值": "J"}, {"字段": "Color", "值": "Black"}, {"字段": "尺寸", "值": "12 in"}, {"字段": "直径", "值": "5/16 in"}]},
    ]
    rows, criteria = _select_variant_rows(catalog, "哪些是16寸J型黑色？")
    assert [row["子ASIN"] for row in rows] == ["MATCH00001"]
    assert set(criteria) >= {"尺寸=16", "j"}


def test_variant_search_supports_or_exclusion_and_numeric_ranges():
    catalog = [
        {"子ASIN": "A", "型号显示名": "black medium", "动态筛选属性": [{"字段": "Color", "值": "Black"}, {"字段": "Length", "值": "12 in"}, {"字段": "Size", "值": "Medium"}]},
        {"子ASIN": "B", "型号显示名": "silver large", "动态筛选属性": [{"字段": "Color", "值": "Silver"}, {"字段": "Length", "值": "16 in"}, {"字段": "Size", "值": "Large"}]},
        {"子ASIN": "C", "型号显示名": "red small", "动态筛选属性": [{"字段": "Color", "值": "Red"}, {"字段": "Length", "值": "14 in"}, {"字段": "Size", "值": "Small"}]},
    ]
    rows, criteria = _select_variant_rows(catalog, "黑色或银色，长度12至16英寸，去掉small")
    assert [row["子ASIN"] for row in rows] == ["A", "B"]
    assert any("black" in value and "silver" in value for value in criteria)
    assert "尺寸=12-16" in criteria


def test_alex_dynamic_scope_filters_provider_attributes_without_category_rules():
    report = _report()
    scope = _alex_dynamic_scope(report, "product_and_competitors", "只分析黑色16英寸")
    assert scope["matched_asins"] == ["CHILD00002"]
    assert scope["matched_variants"] == 1
    assert scope["excluded_variants"] == 1


def test_alex_dynamic_scope_does_not_fall_back_when_attribute_is_unknown():
    try:
        _alex_dynamic_scope(_report(), "product_and_competitors", "只分析绿色款")
    except ValueError as exc:
        assert "未从当前任务" in str(exc) or "没有匹配" in str(exc)
    else:
        raise AssertionError("unknown dynamic attributes must not fall back to all variants")


def test_dynamic_scope_keeps_unscoped_material_but_limits_its_comment_asins():
    records = [{"question": "是否耐用", "scope_status": "任务全体", "scope_child_asins": "CHILD00001、CHILD00002"}]
    narrowed = _restrict_alex_records_to_asins(records, {"CHILD00002"}, "动态筛选：颜色=黑色")
    assert narrowed[0]["scope_child_asins"] == "CHILD00002"
    assert narrowed[0]["scope_status"] == "动态属性筛选"


def test_alex_scope_uses_provider_dynamic_attributes_and_leaf_asin():
    records = _enrich_alex_scope([{"asin": "child00001", "question": "会弯吗？"}], _report())
    assert records[0]["parent_asin"] == "PARENT0001"
    assert records[0]["leaf_asin"] == "CHILD00001"
    assert records[0]["scope_status"] == "子体明确"
    assert records[0]["dynamic_attributes"] == "颜色=红色、尺寸=12英寸"


def test_alex_review_counts_are_scoped_and_not_multiplied_by_question_count():
    report = _report()
    _, label_rows = _alex_label_catalog(report)
    records = {
        "QA0001": {"qa_id": "QA0001", "asin": "CHILD00001", "leaf_asin": "CHILD00001", "scope_status": "子体明确", "question": "会弯吗？"},
        "QA0002": {"qa_id": "QA0002", "asin": "CHILD00001", "leaf_asin": "CHILD00001", "scope_status": "子体明确", "question": "硬土能用吗？"},
    }
    classified = [
        {"qa_id": qa_id, "demand_type": "痛点", "demand_label": "抗弯曲", "related_review_labels": ["容易弯曲"], "validation_status": "强验证", "confidence_score": 0.95, "improvement": "提高结构强度"}
        for qa_id in records
    ]
    enriched, insights = _aggregate_alex_insights(classified, records, label_rows)
    assert len(enriched) == 2
    assert insights[0]["question_count"] == 2
    assert insights[0]["review_mention_count"] == 7
    assert insights[0]["negative_review_count"] == 7
    assert insights[0]["validation_status"] == "评论支持"
    assert "R003" not in insights[0]["review_evidence_ids"]


def test_dynamic_filtered_material_keeps_comment_evidence_and_splits_topics():
    report = _report()
    _, label_rows = _alex_label_catalog(report)
    records = {
        "QA0001": {
            "qa_id": "QA0001", "scope_status": "动态属性筛选",
            "scope_child_asins": "CHILD00001", "question": "一段包含多个主题的材料",
            "answer": "原始长材料", "scope_display": "动态筛选：红色 + 12英寸",
        }
    }
    classified = [
        {"qa_id": "QA0001", "demand_type": "痛点", "demand_label": "抗弯曲",
         "topic_question": "是否容易弯曲？", "topic_answer_summary": "评论中存在弯曲反馈。",
         "related_review_labels": ["容易弯曲"], "validation_status": "评论支持", "confidence_score": 0.95},
        {"qa_id": "QA0001", "demand_type": "痒点", "demand_label": "规格选择",
         "topic_question": "有哪些规格？", "topic_answer_summary": "原材料提出规格比较需求。",
         "related_review_labels": [], "validation_status": "问答需求", "confidence_score": 0.8},
    ]
    enriched, insights = _aggregate_alex_insights(classified, records, label_rows)
    assert [item["topic_id"] for item in enriched] == ["QA0001-01", "QA0001-02"]
    assert enriched[0]["topic_question"] == "是否容易弯曲？"
    assert enriched[0]["topic_answer_summary"] == "评论中存在弯曲反馈。"
    assert enriched[0]["negative_review_count"] == 7
    assert enriched[0]["positive_review_count"] == 0
    assert insights[0]["negative_review_count"] == 7


def test_unscoped_alex_question_cannot_claim_review_validation():
    report = _report()
    _, label_rows = _alex_label_catalog(report)
    records = {"QA0001": {"qa_id": "QA0001", "scope_status": "归属不明", "question": "会弯吗？"}}
    classified = [{"qa_id": "QA0001", "demand_type": "痛点", "demand_label": "抗弯曲", "related_review_labels": ["容易弯曲"], "validation_status": "强验证", "confidence_score": 0.9}]
    _, insights = _aggregate_alex_insights(classified, records, label_rows)
    assert insights[0]["review_mention_count"] == 0
    assert insights[0]["validation_status"] == "问答需求"


def test_pain_with_only_positive_review_support_is_marked_conflict_and_not_boosted():
    report = {
        "aggregates": [{
            "asin": "CHILD00001", "type": "selling_point", "canonical_zh": "结构稳定",
            "mention_count": 80, "evidence_review_keys": ["R001"],
        }],
    }
    _, label_rows = _alex_label_catalog(report)
    records = {"QA0001": {"qa_id": "QA0001", "asin": "CHILD00001", "leaf_asin": "CHILD00001", "scope_status": "子体明确", "question": "结构是否可靠？"}}
    classified = [{"qa_id": "QA0001", "demand_type": "痛点", "demand_label": "结构可靠性", "related_review_labels": ["结构稳定"], "validation_status": "评论支持", "confidence_score": 0.9}]
    enriched, insights = _aggregate_alex_insights(classified, records, label_rows)
    assert enriched[0]["evidence_status"] == "冲突"
    assert insights[0]["negative_review_count"] == 0
    assert insights[0]["positive_review_count"] == 80
    assert insights[0]["importance_score"] == 305


def test_model_json_parser_accepts_fenced_object_but_rejects_array():
    assert _model_json_object('```json\n{"items": []}\n```') == {"items": []}
    try:
        _model_json_object("[]")
    except ValueError as exc:
        assert "顶层" in str(exc)
    else:
        raise AssertionError("array response must be rejected")


def test_model_json_parser_accepts_explanation_suffix_and_trailing_comma():
    assert _model_json_object('结果如下：\n{"items": [],}\n以上为结果 {不要解析这里}') == {"items": []}


def test_deepseek_message_text_supports_list_and_reasoning_fallback():
    assert _model_message_text({"choices": [{"message": {"content": [{"type": "text", "text": '{"items": []}'}]}}]}, is_deepseek=True) == '{"items": []}'
    assert _model_message_text({"choices": [{"message": {"content": "", "reasoning_content": '{"items": []}'}}]}, is_deepseek=True) == '{"items": []}'


def test_deepseek_message_text_reports_empty_structure_without_leaking_body():
    try:
        _model_message_text({"choices": [{"message": {"content": ""}, "finish_reason": "stop"}]}, is_deepseek=True)
    except ValueError as exc:
        assert "content长度=0" in str(exc)
        assert "finish_reason=stop" in str(exc)
    else:
        raise AssertionError("empty model response must be rejected")


def test_alex_classification_items_normalizes_explicit_wrappers_only():
    item = {"qa_id": "QA0001"}
    assert _alex_classification_items({"items": [item]}) == [item]
    assert _alex_classification_items({"results": [item]}) == [item]
    assert _alex_classification_items({"classifications": [item]}) == [item]
    assert _alex_classification_items({"data": {"items": [item]}}) == [item]
    assert _alex_classification_items(item) == [item]


def test_alex_classification_items_rejects_unknown_wrapper_with_safe_keys():
    try:
        _alex_classification_items({"answer": "not logged", "status": "ok"})
    except ValueError as exc:
        assert "answer,status" in str(exc)
        assert "not logged" not in str(exc)
    else:
        raise AssertionError("unknown model wrapper must be rejected")


def test_alex_delimited_items_accepts_supported_formats():
    rows = [
        "ITEM\tQA0001\t痛点\t结构可靠性\t容易弯曲\t评论支持\t0.92",
        "ITEM<TAB>QA0001<TAB>痛点<TAB>结构可靠性<TAB>容易弯曲<TAB>评论支持<TAB>0.92",
        "ITEM | QA0001 | 痛点 | 结构可靠性 | 容易弯曲 | 评论支持 | 0.92",
        "```text\nITEM<TAB>QA0001<TAB>痛点<TAB>结构可靠性<TAB>容易弯曲<TAB>评论支持<TAB>0.92\n```",
    ]
    for value in rows:
        parsed = _alex_delimited_items(value)
        assert parsed[0]["qa_id"] == "QA0001"
        assert parsed[0]["confidence_score"] == 0.92


def test_alex_classification_isolates_one_failed_record(monkeypatch):
    def fake_inner(batch, label_catalog, model_choice=""):
        if batch[0]["qa_id"] == "QA0001":
            raise ValueError("empty model response")
        return [{
            "qa_id": batch[0]["qa_id"], "demand_type": "痒点", "demand_label": "规格信息",
            "related_review_labels": [], "validation_status": "问答需求", "confidence_score": 0.8,
        }]

    monkeypatch.setattr(review_jobs, "_request_alex_classification_inner", fake_inner)
    result, failed = _request_alex_classification(
        [{"qa_id": "QA0001", "question": "失败"}, {"qa_id": "QA0002", "question": "成功"}],
        [],
        "deepseek_v4_1_flash",
    )
    assert [item["qa_id"] for item in result] == ["QA0002"]
    assert [item["qa_id"] for item in failed] == ["QA0001"]


def test_alex_candidate_labels_keeps_related_and_per_type_fallbacks():
    catalog = [
        {"标签": "容易弯曲", "类型": "pain_point", "提及数": 12},
        {"标签": "安装困难", "类型": "pain_point", "提及数": 20},
        {"标签": "结构稳定", "类型": "selling_point", "提及数": 30},
        {"标签": "包装完善", "类型": "selling_point", "提及数": 5},
    ]
    selected = _alex_candidate_labels({"question": "是否容易弯曲？", "answer": "担心在硬土里弯曲"}, catalog)
    labels = {item["标签"] for item in selected}
    assert "容易弯曲" in labels
    assert "结构稳定" in labels


def test_alex_classification_always_calls_model_one_record_at_a_time(monkeypatch):
    calls: list[list[str]] = []

    def fake_inner(batch, label_catalog, model_choice=""):
        calls.append([item["qa_id"] for item in batch])
        return [{
            "qa_id": batch[0]["qa_id"], "demand_type": "痒点", "demand_label": "规格信息",
            "related_review_labels": [], "validation_status": "问答需求", "confidence_score": 0.8,
        }]

    monkeypatch.setattr(review_jobs, "_request_alex_classification_inner", fake_inner)
    result, failed = _request_alex_classification(
        [{"qa_id": "QA0001", "question": "规格？"}, {"qa_id": "QA0002", "question": "包装？"}],
        [{"标签": "规格匹配", "类型": "unmet_need", "提及数": 3}],
        "deepseek_v4_1_flash",
    )
    assert calls == [["QA0001"], ["QA0002"]]
    assert [item["qa_id"] for item in result] == ["QA0001", "QA0002"]
    assert failed == []


def test_chat_context_retrieves_dynamic_variant_attributes(tmp_path):
    report = _report()
    report["评论总数"] = 27
    (tmp_path / "评论分析结构化结果.json").write_text(
        json.dumps(report, ensure_ascii=False), encoding="utf-8"
    )
    context = _chat_context(tmp_path, "这些产品有哪些型号和颜色？")
    assert "动态属性确定性筛选：已检查 2/2 个子体" in context
    assert "父体 PARENT0001；子体 CHILD00001" in context
    assert "颜色=红色、尺寸=12英寸" in context


def test_chat_context_labels_include_asin_and_denominator(tmp_path):
    report = _report()
    report["aggregates"][0]["review_total"] = 10
    report["aggregates"][0]["mention_rate"] = 0.7
    (tmp_path / "评论分析结构化结果.json").write_text(
        json.dumps(report, ensure_ascii=False), encoding="utf-8"
    )
    context = _chat_context(tmp_path, "主要痛点是什么？")
    assert "[CHILD00001；父体=PARENT0001；型号=红色 12英寸] 容易弯曲：提及 7/10（率 70.0%）" in context


def test_chat_context_does_not_mix_markdown_numbers_when_json_exists(tmp_path):
    (tmp_path / "评论分析结构化结果.json").write_text(
        json.dumps({"产品ASIN": "B000000001", "评论总数": 12}, ensure_ascii=False), encoding="utf-8"
    )
    (tmp_path / "评论分析总结.md").write_text("错误旧口径：评论 9999 条", encoding="utf-8")
    context = _chat_context(tmp_path, "评论有多少？")
    assert "评论总数：12" in context
    assert "9999" not in context


def test_model_stream_text_accepts_structured_content_blocks():
    assert _model_stream_text({"text": "第一段"}) == "第一段"
    assert _model_stream_text([{"type": "text", "text": "甲"}, {"content": "乙"}]) == "甲乙"
    assert _model_stream_text(None) == ""


def test_markdown_research_material_is_split_without_becoming_fake_qa():
    text = """### **16寸J形地钉厚度规格对比**

**超厚型 (≥9mm) - 重型应用**

| 品牌 | 厚度 | 包装 | 单价 |
| --- | --- | --- | --- |
| MSWY | 9.5毫米 | 20件装 | 1.95美元 |

### **厚度性能分析**

9.5mm 适合重型应用；7.9mm 适合通用户外应用。
"""
    records = parse_alex_qa_text(text)
    assert len(records) == 2
    assert records[0]["question"] == "（调研材料）16寸J形地钉厚度规格对比"
    assert "| MSWY | 9.5毫米 |" in records[0]["answer"]
    assert records[1]["question"] == "（调研材料）16寸J形地钉厚度规格对比｜厚度性能分析"
    assert all(item["evidence_status"] == "外部材料待评论交叉验证" for item in records)


def test_unscoped_material_uses_explicit_product_scope():
    report = _report()
    report["产品ASIN"] = "PARENT0001"
    report["产品成员ASIN"] = ["CHILD00001", "CHILD00002"]
    records = _apply_alex_scope_mode([{"question": "会弯吗？", "scope_status": "归属不明"}], report, "product")
    assert records[0]["scope_status"] == "任务产品"
    assert records[0]["scope_child_asins"] == "CHILD00001、CHILD00002"
    assert records[0]["scope_display"] == "仅产品（2 个有评论标签的 ASIN）"


def test_source_asin_scope_rejects_unresolved_material():
    try:
        _apply_alex_scope_mode([{"question": "会弯吗？", "scope_status": "归属不明"}], _report(), "source_asin")
    except ValueError as exc:
        assert "没有可识别的 ASIN" in str(exc)
    else:
        raise AssertionError("unresolved source scope must be rejected")


def test_chat_context_finds_specific_fine_label_before_broad_dimension(tmp_path):
    report = _report()
    report["aggregates"][0].update({
        "type_zh": "痛点", "review_total": 10, "mention_rate": 0.7,
        "fine_labels": [{"fine_label_zh": "弯曲", "mention_count": 7}],
    })
    (tmp_path / "评论分析结构化结果.json").write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
    context = _chat_context(tmp_path, "红色12英寸是否弯曲？")
    assert "容易弯曲" in context
    assert "细标签=弯曲" in context
    assert "负面问题，提及率越高通常表示风险越高" in context


def test_rufus_workbook_exposes_coverage_and_shows_zero_counts(tmp_path):
    report = {
        "Alex问答": [{"qa_id": "QA0001", "question": "会弯吗？", "answer": "待验证", "scope_status": "任务产品", "scope_display": "仅产品", "demand_type": "痛点", "demand_label": "抗弯曲", "evidence_status": "问答需求"}],
        "Alex需求洞察": [{"demand_type": "痛点", "priority": "P0", "demand_label": "抗弯曲", "question_count": 1, "validation_status": "问答需求", "confidence": "中（待确认）", "representative_question": "会弯吗？", "improvement": "增加结构验证", "importance_score": 305}],
    }
    path = tmp_path / "qa.xlsx"
    _write_rufus_alex_workbook(path, report)
    import openpyxl
    workbook = openpyxl.load_workbook(path, data_only=True)
    cross = workbook["Rufus_Alex交叉验证"]
    assert "原始材料 1 条｜问答拆分主题 1 个" in cross["A3"].value
    assert "按引用评论归并后 1 条" in cross["A3"].value
    assert "证据覆盖率 0.0%" in cross["A3"].value
    summary = workbook["评论分析总结"]
    assert summary["A4"].value == "分类"
    assert summary["A6"].value == "改进建议（按卖点类型汇总）"


def test_rufus_workbook_merges_insights_quoting_same_reviews(tmp_path):
    """同一批评论被不同问答应答出两个近义母标签时，表1 只留一行（修复同簇评论被拆成多行）。"""
    report = {
        "Alex问答": [{"qa_id": "QA0001", "question": "会弯吗？", "answer": "x"}],
        "Alex需求洞察": [
            {"demand_type": "痛点", "demand_label": "抗弯曲", "representative_question": "会弯吗？", "review_evidence_ids": "E1、E2"},
            {"demand_type": "痛点", "demand_label": "结构强度", "representative_question": "耐用吗？", "review_evidence_ids": "E2、E1"},
        ],
        "evidence": [
            {"stable_evidence_id": "E1", "canonical_zh": "抗弯曲", "fine_label_zh": "容易弯曲", "original_review": "bent easily"},
            {"stable_evidence_id": "E2", "canonical_zh": "抗弯曲", "fine_label_zh": "太薄太短", "original_review": "too thin"},
        ],
        "aggregates": [],
    }
    path = tmp_path / "qa.xlsx"
    _write_rufus_alex_workbook(path, report)
    import openpyxl
    workbook = openpyxl.load_workbook(path, data_only=False)
    cross = workbook["Rufus_Alex交叉验证"]
    rows = [row for row in cross.iter_rows(min_row=5, values_only=True) if str(row[0] or "") not in {"", "说明"}]
    assert len(rows) == 1                     # 两条洞察 → 一行
    assert rows[0][4] == "抗弯曲"              # 母标签取评论侧规范名
    assert str(rows[0][6]) == "2"             # 评论提及数
    assert "查看 2 条证据" in str(rows[0][9])  # 证据数与提及数同口径


def test_refresh_alex_report_does_not_rewrite_main_report(tmp_path, monkeypatch):
    main_json = tmp_path / review_jobs._DOWNLOADS["json"][0]
    main_xlsx = tmp_path / review_jobs._DOWNLOADS["report_xlsx"][0]
    main_md = tmp_path / review_jobs._DOWNLOADS["markdown"][0]
    main_json.write_text('{"主报告":"保持不变"}', encoding="utf-8")
    main_xlsx.write_bytes(b"main-workbook")
    main_md.write_text("main markdown", encoding="utf-8")
    monkeypatch.setattr(review_jobs, "_job_dir", lambda _job_id: tmp_path)

    before = {path: path.read_bytes() for path in (main_json, main_xlsx, main_md)}
    downloads = review_jobs._refresh_alex_reports("JOB0001", {"Alex问答": [], "Alex需求洞察": []})

    assert all(path.read_bytes() == content for path, content in before.items())
    assert (tmp_path / review_jobs._DOWNLOADS["qa_xlsx"][0]).is_file()
    assert "qa_xlsx" in downloads

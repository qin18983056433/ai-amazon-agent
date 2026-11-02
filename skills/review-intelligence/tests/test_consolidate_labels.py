from __future__ import annotations

import importlib.util
from pathlib import Path
import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "consolidate_labels.py"
SPEC = importlib.util.spec_from_file_location("consolidate_labels", SCRIPT)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def response(content: str) -> dict:
    return {"choices": [{"message": {"content": content}}]}


def test_parse_plain_json():
    assert MODULE._parse_response(response('{"mappings":[]}')) == {"mappings": []}


def test_parse_markdown_json_fence():
    assert MODULE._parse_response(response('```json\n{"mappings":[]}\n```')) == {"mappings": []}


def test_parse_json_with_explanatory_suffix():
    assert MODULE._parse_response(response('结果如下：{"mappings":[]} 完成')) == {"mappings": []}


def test_parse_reasoning_content_when_content_is_empty():
    payload = {"choices": [{"message": {"content": "", "reasoning_content": '{"mappings":[]}'}}]}
    assert MODULE._parse_response(payload) == {"mappings": []}


def test_parse_reasoning_when_content_is_whitespace():
    payload = {"choices": [{"message": {"content": "   ", "reasoning_content": '{"mappings":[]}'}}]}
    assert MODULE._parse_response(payload) == {"mappings": []}


def test_parse_segmented_content():
    payload = {"choices": [{"message": {"content": [{"type": "output_text", "text": '{"mappings":[]}'}]}}]}
    assert MODULE._parse_response(payload) == {"mappings": []}


def test_parse_skips_non_json_prefix_object_and_finds_payload():
    payload = response('diagnostic {not json} final {"mappings":[]}')
    assert MODULE._parse_response(payload) == {"mappings": []}


def test_parse_repairs_trailing_and_duplicate_commas():
    payload = response('{"mappings":[{"label_id":"x","parent_id":"p"},,],}')
    assert MODULE._parse_response(payload) == {
        "mappings": [{"label_id": "x", "parent_id": "p"}],
    }


def test_punctuation_repair_never_changes_text_inside_strings():
    payload = response('{"mappings":[{"label_id":"x,}","parent_id":"p } { q"},],}')
    assert MODULE._parse_response(payload) == {
        "mappings": [{"label_id": "x,}", "parent_id": "p } { q"}],
    }


def test_parse_unwraps_provider_result_object():
    payload = response('{"result":{"mappings":[]}}')
    assert MODULE._parse_response(payload) == {"mappings": []}


@pytest.mark.parametrize("alias", ["assignments", "labels", "results"])
def test_parse_normalizes_pro_assignment_aliases(alias):
    payload = response(__import__("json").dumps({
        alias: [{"label_id": "id-1", "parent_id": "durability"}],
    }))

    assert MODULE._parse_response(payload) == {
        "mappings": [{"label_id": "id-1", "parent_id": "durability"}],
    }


def test_parse_normalizes_direct_label_parent_map():
    payload = response('{"a74f18542b7f610f":"packaging_quantity_issue","d45e21274fc97dc2":"bending_deformation"}')

    assert MODULE._parse_response(payload) == {"mappings": [
        {"label_id": "a74f18542b7f610f", "parent_id": "packaging_quantity_issue"},
        {"label_id": "d45e21274fc97dc2", "parent_id": "bending_deformation"},
    ]}


def test_grouped_parent_map_requires_known_parent_and_full_coverage():
    parsed = MODULE._parse_response(response(
        '{"durability":["1111111111111111"],"ease_of_use":["2222222222222222"]}'
    ))

    assert MODULE._validated_assignments(
        parsed,
        ["1111111111111111", "2222222222222222"],
        {"durability", "ease_of_use"},
    ) == [
        {"label_id": "1111111111111111", "parent_id": "durability"},
        {"label_id": "2222222222222222", "parent_id": "ease_of_use"},
    ]


def test_grouped_parent_map_rejects_model_invented_parent():
    parsed = MODULE._parse_response(response(
        '{"invented_bucket":["1111111111111111"]}'
    ))

    with pytest.raises(MODULE.ProviderOutputError, match="unknown grouped parent"):
        MODULE._validated_assignments(
            parsed, ["1111111111111111"], {"durability"},
        )


def test_assignment_coverage_error_lists_missing_ids():
    with pytest.raises(MODULE.ProviderOutputError, match="2222222222222222"):
        MODULE._validated_assignments(
            {"mappings": [{"label_id": "1111111111111111", "parent_id": "durability"}]},
            ["1111111111111111", "2222222222222222"], {"durability"},
        )


def test_syntax_retry_formats_previous_output_without_reanalysis(monkeypatch):
    monkeypatch.setattr(MODULE.time, "sleep", lambda _seconds: None)
    calls = []

    def transport(request, _timeout):
        calls.append(request)
        if len(calls) == 1:
            return response('{"mappings":[{"label_id":"x" "parent_id":"p"}]}')
        return response('{"mappings":[{"label_id":"x","parent_id":"p"}]}')

    result = MODULE._request_with_retry(
        transport,
        {"messages": [{"role": "system", "content": "test"}]},
        10,
        lambda parsed: MODULE._validated_assignments(parsed, ["x"], {"p"}),
    )

    assert result == [{"label_id": "x", "parent_id": "p"}]
    assert calls[1]["messages"][-2]["role"] == "assistant"
    assert "syntax repair only" in calls[1]["messages"][-1]["content"]


def test_empty_model_output_stops_before_false_validated_report(monkeypatch):
    monkeypatch.setattr(MODULE.time, "sleep", lambda _seconds: None)
    rows = [{"label_id": "x", "fine_label_en": "bends easily", "fine_label_zh": "容易弯曲"}]
    with pytest.raises(MODULE.ProviderOutputError):
        MODULE.consolidate_type(lambda *_args: response(""), "model", "pain_point", rows, 10)


def test_invalid_mapping_shape_retries_then_stops(monkeypatch):
    monkeypatch.setattr(MODULE.time, "sleep", lambda _seconds: None)
    calls = []
    rows = [{"label_id": "x", "fine_label_en": "durable", "fine_label_zh": "耐用"}]

    def transport(*_args):
        calls.append(1)
        return response('{"parents":{}}')

    with pytest.raises(MODULE.ProviderOutputError):
        MODULE.consolidate_type(transport, "model", "selling_point", rows, 10)

    assert len(calls) == 3


def test_retry_adds_validation_repair_instruction(monkeypatch):
    monkeypatch.setattr(MODULE.time, "sleep", lambda _seconds: None)
    calls = []

    def transport(request, _timeout):
        calls.append(request)
        if len(calls) == 1:
            return response('{"parents":[{"parent_id":"p","parent_en":"","parent_zh":""}]}')
        return response('{"parents":[{"parent_id":"p","parent_en":"durability","parent_zh":"坚固耐用"}]}')

    request = {"messages": [{"role": "system", "content": "test"}]}
    result = MODULE._request_with_retry(
        transport, request, 10, lambda parsed: MODULE._validated_taxonomy(parsed, 2),
    )
    assert result[0]["parent_zh"] == "坚固耐用"
    assert len(calls[1]["messages"]) == 2
    assert "must be non-empty" in calls[1]["messages"][-1]["content"]


def test_assignment_accepts_unique_parent_name_alias_without_guessing():
    parents = [
        {"parent_id": "durability", "parent_en": "structural durability", "parent_zh": "坚固耐用"},
        {"parent_id": "ease", "parent_en": "ease of use", "parent_zh": "使用方便"},
    ]
    parsed = {"mappings": [{"label_id": "label-1", "parent_id": "坚固耐用"}]}

    result = MODULE._validated_assignments(
        parsed, ["label-1"], {"durability", "ease"}, parents,
    )

    assert result == [{"label_id": "label-1", "parent_id": "durability"}]


def test_assignment_rejects_unknown_parent_alias_and_lists_allowed_ids():
    with pytest.raises(MODULE.ProviderOutputError, match="allowed parent ids are: durability, ease"):
        MODULE._validated_assignments(
            {"mappings": [{"label_id": "label-1", "parent_id": "unrelated"}]},
            ["label-1"], {"durability", "ease"},
            [{"parent_id": "durability", "parent_en": "durability", "parent_zh": "耐用"}],
        )


def test_generic_parent_retry_names_rejected_bucket_and_recovers(monkeypatch):
    monkeypatch.setattr(MODULE.time, "sleep", lambda _seconds: None)
    calls = []

    def transport(request, _timeout):
        calls.append(request)
        if len(calls) < 2:
            return response('{"parents":[{"parent_id":"generic","parent_en":"general product quality","parent_zh":"一般产品质量"}]}')
        return response('{"parents":[{"parent_id":"durability","parent_en":"structural durability","parent_zh":"结构耐用性"}]}')

    request = {"messages": [{"role": "system", "content": "test"}]}
    result = MODULE._request_with_retry(
        transport, request, 10,
        lambda parsed: MODULE._validated_parent_names(
            MODULE._validated_taxonomy(parsed, 2), "selling_point"
        ),
    )

    assert result[0]["parent_zh"] == "结构耐用性"
    assert len(calls) == 2
    assert "general product quality / 一般产品质量" in calls[1]["messages"][-1]["content"]
    assert "concrete reusable business concept" in calls[1]["messages"][-1]["content"]


def test_taxonomy_discards_empty_and_duplicate_rows_but_keeps_valid_parents():
    parsed = {"parents": [
        {"parent_id": "", "parent_en": "", "parent_zh": ""},
        {"parent_id": "durability", "parent_en": "durability", "parent_zh": "坚固耐用"},
        {"parent_id": "durability", "parent_en": "durability", "parent_zh": "坚固耐用"},
        {"parent_id": "ease", "parent_en": "ease of use", "parent_zh": "易于使用"},
    ]}
    assert MODULE._validated_taxonomy(parsed, 12) == [
        {"parent_id": "durability", "parent_en": "durability", "parent_zh": "坚固耐用"},
        {"parent_id": "ease", "parent_en": "ease of use", "parent_zh": "易于使用"},
    ]


def test_taxonomy_rejects_when_all_rows_are_empty():
    with pytest.raises(MODULE.ProviderOutputError, match="no valid"):
        MODULE._validated_taxonomy({"parents": [{"parent_id": "", "parent_en": "", "parent_zh": ""}]}, 5)


@pytest.mark.parametrize("parent_en,parent_zh", [
    ("general ground anchoring", "一般地面固定"),
    ("miscellaneous use", "杂项用途"),
    ("other scenarios", "其他场景"),
])
def test_generic_catch_all_parent_names_are_rejected(parent_en, parent_zh):
    with pytest.raises(MODULE.ProviderOutputError, match="generic catch-all"):
        MODULE._validated_parent_names(
            [{"parent_id": "garbage", "parent_en": parent_en, "parent_zh": parent_zh}],
            "scenario",
        )


def test_initial_taxonomy_drops_generic_bucket_when_enough_concrete_parents_remain():
    parents = [
        {"parent_id": "fence", "parent_en": "Fence and barrier securing", "parent_zh": "围栏与屏障固定"},
        {"parent_id": "garden", "parent_en": "Garden structure support", "parent_zh": "花园结构支撑"},
        {"parent_id": "shelter", "parent_en": "Tent and shelter anchoring", "parent_zh": "帐篷与棚体锚固"},
        {"parent_id": "decor", "parent_en": "Seasonal display anchoring", "parent_zh": "季节展示固定"},
        {"parent_id": "misc", "parent_en": "Miscellaneous Outdoor Item Anchoring", "parent_zh": "其他户外物品固定"},
    ]

    result = MODULE._validated_initial_parent_names(parents, "scenario", 4)

    assert [row["parent_id"] for row in result] == ["fence", "garden", "shelter", "decor"]


def test_initial_taxonomy_rejects_generic_bucket_when_too_few_concrete_parents_remain():
    parents = [
        {"parent_id": "fence", "parent_en": "Fence securing", "parent_zh": "围栏固定"},
        {"parent_id": "misc", "parent_en": "Miscellaneous Outdoor Item Anchoring", "parent_zh": "其他户外物品固定"},
    ]

    with pytest.raises(MODULE.ProviderOutputError, match="generic catch-all"):
        MODULE._validated_initial_parent_names(parents, "scenario", 4)


def test_partial_type_cache_reuses_complete_types_across_continuation_models(tmp_path):
    candidates = {
        "scenario": [{"label_id": "s1"}],
        "pain_point": [{"label_id": "p1"}],
    }
    path = tmp_path / "labels.partial.json"
    MODULE._write_partial_responses(
        path, data_hash="hash", model="pro", model_version="api",
        responses={"scenario": [{"label_id": "s1", "parent_en": "fixing", "parent_zh": "固定"}]},
    )

    loaded = MODULE._load_partial_responses(
        path, data_hash="hash", model="flash", model_version="api-v2", candidates=candidates,
    )

    assert list(loaded) == ["scenario"]
    assert MODULE._partial_model_provenance(path, loaded, "flash") == {"scenario": "pro"}


def test_taxonomy_then_constrained_assignment_reduces_output_vocabulary(monkeypatch):
    # This test covers taxonomy/assignment/reconciliation; newer optional audits
    # have their own transport contract and are tested separately below.
    monkeypatch.setattr(MODULE, '_audit_parent_breadth', lambda *_args, **_kwargs: None)
    monkeypatch.setattr(MODULE, '_split_broadest_parent', lambda *_args, **_kwargs: None)
    rows = [{"label_id": f"id-{index}", "fine_label_en": f"label {index}", "fine_label_zh": f"标签{index}", "mention_count": 1, "samples": []} for index in range(12)]
    calls = []

    def transport(request, _timeout):
        calls.append(request)
        payload = __import__("json").loads(request["messages"][1]["content"])
        if "source_parents" in payload:
            return response(__import__("json").dumps({
                "parents": [
                    {"parent_id": row["parent_id"], "parent_en": row["parent_en"], "parent_zh": row["parent_zh"]}
                    for row in payload["source_parents"]
                ],
                "mappings": [
                    {"source_parent_id": row["parent_id"], "parent_id": row["parent_id"]}
                    for row in payload["source_parents"]
                ],
            }))
        if "parents" not in payload:
            return response(__import__("json").dumps({"parents": [
                {"parent_id": "durability", "parent_en": "durability", "parent_zh": "坚固耐用"},
                {"parent_id": "ease", "parent_en": "ease of use", "parent_zh": "易于使用"},
            ]}))
        parent_ids = [row["parent_id"] for row in payload["parents"]]
        return response(__import__("json").dumps({"mappings": [
            {"label_id": row["label_id"], "parent_id": parent_ids[0] if index < 8 else parent_ids[1]}
            for index, row in enumerate(payload["labels"])
        ]}))

    mappings = MODULE.consolidate_type(transport, "model", "selling_point", rows, 10)
    assert len(calls) == 3
    assert len(mappings) == 12
    assert {row["parent_zh"] for row in mappings} == {"坚固耐用", "易于使用"}
    assert all(row["fallback"] is False for row in mappings)


def test_failed_reconciliation_keeps_validated_initial_taxonomy(monkeypatch):
    monkeypatch.setattr(MODULE.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(MODULE, '_audit_parent_breadth', lambda *_args, **_kwargs: None)
    monkeypatch.setattr(MODULE, '_split_broadest_parent', lambda *_args, **_kwargs: None)
    rows = [
        {"label_id": f"id-{index}", "fine_label_en": f"scene {index}",
         "fine_label_zh": f"场景{index}", "mention_count": 1, "samples": []}
        for index in range(8)
    ]
    calls = []

    def transport(request, _timeout):
        calls.append(request)
        payload = __import__("json").loads(request["messages"][1]["content"])
        if "source_parents" in payload:
            return response(__import__("json").dumps({
                "parents": [{
                    "parent_id": "misc", "parent_en": "Miscellaneous Outdoor Anchoring",
                    "parent_zh": "其他户外固定",
                }],
                "mappings": [
                    {"source_parent_id": row["parent_id"], "parent_id": "misc"}
                    for row in payload["source_parents"]
                ],
            }))
        if "parents" not in payload:
            return response(__import__("json").dumps({"parents": [
                {"parent_id": "fence", "parent_en": "Fence securing", "parent_zh": "围栏固定"},
                {"parent_id": "garden", "parent_en": "Garden support", "parent_zh": "花园支撑"},
            ]}))
        parent_ids = [row["parent_id"] for row in payload["parents"]]
        return response(__import__("json").dumps({"mappings": [
            {"label_id": row["label_id"], "parent_id": parent_ids[0] if index < 4 else parent_ids[1]}
            for index, row in enumerate(payload["labels"])
        ]}))

    mappings = MODULE.consolidate_type(transport, "model", "scenario", rows, 10)

    assert len(mappings) == 8
    assert {row["parent_zh"] for row in mappings} == {"围栏固定", "花园支撑"}
    assert all(row["reconciliation_fallback"] is True for row in mappings)
    assert len(calls) == 4  # taxonomy + assignment + two bounded reconciliation attempts


def test_breadth_audit_cannot_merge_or_drop_parents(monkeypatch):
    monkeypatch.setattr(MODULE.time, 'sleep', lambda _seconds: None)
    parents = [{'parent_id': 'a', 'parent_en': 'Garden', 'parent_zh': '花园'}, {'parent_id': 'b', 'parent_en': 'Fence', 'parent_zh': '围栏'}]
    def transport(request, _timeout):
        payload = __import__('json').loads(request['messages'][1]['content'])
        assert payload['parents'] == parents
        return response(__import__('json').dumps({'parents': parents[:1]}))
    with pytest.raises(MODULE.ProviderOutputError, match='merged or dropped'):
        MODULE._audit_parent_breadth(transport, 'model', 'scenario', parents, 10)


def test_small_taxonomy_allows_singletons_but_preserves_all_assignments():
    rows = [{'label_id': str(i), 'fine_label_en': f'label{i}', 'fine_label_zh': f'标签{i}'} for i in range(10)]
    parents = [{'parent_id': str(i), 'parent_en': f'group{i}', 'parent_zh': f'组{i}'} for i in range(10)]
    mappings = [{'label_id': str(i), 'parent_id': str(i)} for i in range(10)]
    assert MODULE._validated_bucket_quality(rows, mappings, parents) == mappings


def test_parent_reconciliation_merges_same_job_with_location_or_outcome_detail():
    rows = [
        {"label_id": "fence", "fine_label_en": "secure animal fence", "fine_label_zh": "固定动物围栏", "mention_count": 5},
        {"label_id": "bottom", "fine_label_en": "secure fence bottom so dog cannot escape", "fine_label_zh": "固定围栏底部防止狗逃跑", "mention_count": 4},
        {"label_id": "repair", "fine_label_en": "repair damaged fence", "fine_label_zh": "修复损坏围栏", "mention_count": 2},
    ]
    parents = [
        {"parent_id": "fence", "parent_en": "securing animal fences", "parent_zh": "固定动物围栏"},
        {"parent_id": "bottom", "parent_en": "securing fence bottoms for pet containment", "parent_zh": "固定围栏底部防逃"},
        {"parent_id": "repair", "parent_en": "repairing damaged fences", "parent_zh": "修复损坏围栏"},
    ]
    assignments = [
        {"label_id": "fence", "parent_id": "fence"},
        {"label_id": "bottom", "parent_id": "bottom"},
        {"label_id": "repair", "parent_id": "repair"},
    ]
    captured = {}

    def transport(request, _timeout):
        captured.update(__import__("json").loads(request["messages"][1]["content"]))
        return response(__import__("json").dumps({
            "parents": [
                {"parent_id": "animal_fence", "parent_en": "securing fences and animal enclosures", "parent_zh": "固定围栏与动物围护设施"},
                {"parent_id": "fence_repair", "parent_en": "repairing damaged fences", "parent_zh": "修复损坏围栏"},
            ],
            "mappings": [
                {"source_parent_id": "fence", "parent_id": "animal_fence"},
                {"source_parent_id": "bottom", "parent_id": "animal_fence"},
                {"source_parent_id": "repair", "parent_id": "fence_repair"},
            ],
        }))

    final_parents, mappings = MODULE._reconciliation_request(
        transport, "model", "scenario", rows, parents, assignments, 10,
    )

    assert len(final_parents) == 2
    assert [row["parent_id"] for row in mappings[:2]] == ["animal_fence", "animal_fence"]
    assert captured["source_parents"][1]["representative_children"][0]["fine_label_zh"] == "固定围栏底部防止狗逃跑"


def test_large_label_set_assigns_in_bounded_chunks():
    rows = [{"label_id": f"id-{index}", "fine_label_en": f"label {index}", "fine_label_zh": f"标签{index}", "mention_count": 1, "samples": []} for index in range(61)]
    call_sizes = []

    def transport(request, _timeout):
        payload = __import__("json").loads(request["messages"][1]["content"])
        labels = payload["labels"]
        if "parents" not in payload:
            call_sizes.append(len(labels))
            return response('{"parents":[{"parent_id":"p","parent_en":"shared","parent_zh":"共同母标签"}]}')
        call_sizes.append(len(labels))
        parent_id = payload["parents"][0]["parent_id"]
        return response(__import__("json").dumps({"mappings": [
            {"label_id": row["label_id"], "parent_id": parent_id} for row in labels
        ]}))

    mappings = MODULE.consolidate_type(transport, "model", "selling_point", rows, 10)
    assert call_sizes == [60, 1, 20, 20, 20, 1]
    assert len(mappings) == len(rows)
    assert {row["label_id"] for row in mappings} == {row["label_id"] for row in rows}
    assert {row["parent_zh"] for row in mappings} == {"共同母标签"}


def test_safe_mode_uses_smaller_taxonomy_and_assignment_chunks():
    rows = [{"label_id": f"id-{index}", "fine_label_en": f"label {index}", "fine_label_zh": f"标签{index}", "mention_count": 1} for index in range(31)]
    taxonomy_sizes = []
    assignment_sizes = []

    def transport(request, _timeout):
        payload = __import__("json").loads(request["messages"][1]["content"])
        if "source_parents" in payload:
            parents = payload["source_parents"]
            return response(__import__("json").dumps({
                "parents": [{"parent_id": row["parent_id"], "parent_en": row["parent_en"], "parent_zh": row["parent_zh"]} for row in parents],
                "mappings": [{"source_parent_id": row["parent_id"], "parent_id": row["parent_id"]} for row in parents],
            }))
        labels = payload["labels"]
        if "parents" not in payload:
            taxonomy_sizes.append(len(labels))
            return response('{"parents":[{"parent_id":"p","parent_en":"shared","parent_zh":"共同母标签"}]}')
        assignment_sizes.append(len(labels))
        parent_id = payload["parents"][0]["parent_id"]
        return response(__import__("json").dumps({"mappings": [
            {"label_id": row["label_id"], "parent_id": parent_id} for row in labels
        ]}))

    mappings = MODULE.consolidate_type(
        transport, "model", "selling_point", rows, 10,
        taxonomy_chunk_size=10, assignment_chunk_size=5,
    )

    assert max(taxonomy_sizes) <= 10
    assert max(assignment_sizes) <= 5
    assert len(mappings) == 31


def test_capable_model_keeps_original_global_taxonomy_path_when_input_is_safe():
    rows = [{"label_id": f"id-{index}", "fine_label_en": f"label {index}", "fine_label_zh": f"标签{index}", "mention_count": 1} for index in range(100)]
    assert MODULE._can_use_global_taxonomy("deepseek-v4-flash", rows) is True
    assert MODULE._can_use_global_taxonomy("qwen3.8:27b", rows) is False


def test_token_estimate_can_force_hierarchy_below_model_label_limit():
    rows = [{"label_id": f"id-{index}", "fine_label_en": "long " * 500, "fine_label_zh": "很长" * 500, "mention_count": 1} for index in range(20)]
    assert len(rows) < MODULE._taxonomy_input_limits("gpt-5.6-sol")[0]
    assert MODULE._can_use_global_taxonomy("gpt-5.6-sol", rows) is False


def test_model_requests_exclude_evidence_samples_and_bound_output():
    rows = [{
        "label_id": "id-1", "fine_label_en": "secure garden fence",
        "fine_label_zh": "固定花园围栏", "mention_count": 3,
        "samples": ["a very long review quote that must not enter consolidation"],
    }]
    captured = []

    def transport(request, _timeout):
        captured.append(request)
        payload = __import__("json").loads(request["messages"][1]["content"])
        if "parents" not in payload:
            return response('{"parents":[{"parent_id":"fence","parent_en":"securing fences","parent_zh":"固定围栏设施"}]}')
        parent_id = payload["parents"][0]["parent_id"]
        return response(__import__("json").dumps({"mappings": [{"label_id": "id-1", "parent_id": parent_id}]}))

    MODULE.consolidate_type(transport, "model", "scenario", rows, 10)

    assert len(captured) == 2
    assert all(request["max_tokens"] == MODULE.CONSOLIDATION_OUTPUT_TOKENS for request in captured)
    assert all("samples" not in request["messages"][1]["content"] for request in captured)


def test_medium_reasoning_is_forwarded_without_deepseek_thinking_flag():
    rows = [{"label_id": "id-1", "fine_label_en": "durable", "fine_label_zh": "耐用", "mention_count": 2}]
    captured = {}

    def transport(request, _timeout):
        captured.update(request)
        return response('{"parents":[{"parent_id":"durability","parent_en":"durability","parent_zh":"坚固耐用"}]}')

    MODULE._taxonomy_request(transport, "gpt-5.6-sol", "selling_point", rows, 10, "medium")

    assert captured["reasoning_effort"] == "medium"
    assert "thinking" not in captured


def test_taxonomy_prompt_explicitly_forbids_empty_parents():
    rows = [{"label_id": "id-1", "fine_label_en": "durable", "fine_label_zh": "耐用", "mention_count": 2}]
    captured = {}

    def transport(request, _timeout):
        captured.update(__import__("json").loads(request["messages"][1]["content"]))
        return response('{"parents":[{"parent_id":"durability","parent_en":"durability","parent_zh":"坚固耐用"}]}')

    parents = MODULE._taxonomy_request(transport, "model", "selling_point", rows, 10)

    assert parents[0]["parent_id"] == "durability"
    assert MODULE._minimum_parents('selling_point', len(rows)) == 1
    assert captured["required_output"]["parents_must_not_be_empty"] is True


def test_identity_taxonomy_is_rejected_for_nontrivial_input(monkeypatch):
    monkeypatch.setattr(MODULE.time, "sleep", lambda _seconds: None)
    rows = [{"label_id": f"id-{index}", "fine_label_en": f"label {index}", "fine_label_zh": f"标签{index}"} for index in range(8)]

    def transport(request, _timeout):
        labels = __import__("json").loads(request["messages"][1]["content"])["labels"]
        return response(__import__("json").dumps({"parents": [
            {"parent_id": f"p{index}", "parent_en": row["fine_label_en"], "parent_zh": row["fine_label_zh"]}
            for index, row in enumerate(labels)
        ]}))

    with pytest.raises(MODULE.ProviderOutputError, match="did not consolidate"):
        MODULE.consolidate_type(transport, "model", "scenario", rows, 10)


def test_bucket_quality_rejects_fragmented_singleton_heavy_mapping():
    rows = [
        {"label_id": f"id-{index}", "fine_label_en": f"fine {index}", "fine_label_zh": f"细标签{index}"}
        for index in range(100)
    ]
    parents = [
        {"parent_id": f"p{index}", "parent_en": f"group {index}", "parent_zh": f"分组{index}"}
        for index in range(70)
    ]
    mappings = [
        {"label_id": row["label_id"], "parent_id": f"p{min(index, 69)}"}
        for index, row in enumerate(rows)
    ]

    with pytest.raises(MODULE.ProviderOutputError, match="only one fine label"):
        MODULE._validated_bucket_quality(rows, mappings, parents)


def test_bucket_quality_reports_compression_singletons_and_identity():
    rows = [
        {"label_id": "a", "fine_label_en": "easy setup", "fine_label_zh": "安装简单"},
        {"label_id": "b", "fine_label_en": "quick installation", "fine_label_zh": "快速安装"},
        {"label_id": "c", "fine_label_en": "durable", "fine_label_zh": "耐用"},
    ]
    parents = [
        {"parent_id": "p1", "parent_en": "ease of installation", "parent_zh": "安装便利"},
        {"parent_id": "p2", "parent_en": "durable", "parent_zh": "耐用"},
    ]
    mappings = [
        {"label_id": "a", "parent_id": "p1"},
        {"label_id": "b", "parent_id": "p1"},
        {"label_id": "c", "parent_id": "p2"},
    ]

    metrics = MODULE._bucket_quality_metrics(rows, mappings, parents)

    assert metrics["parent_count"] == 2
    assert metrics["compression_ratio"] == pytest.approx(2 / 3)
    assert metrics["singleton_parent_ratio"] == pytest.approx(1 / 2)
    assert metrics["identity_mapping_ratio"] == pytest.approx(1 / 3)

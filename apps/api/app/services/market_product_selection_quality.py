"""Additional v1.1 gates for newly received final selection reports.

These check the Hermes audit envelope, not the underlying market observations.
Hermes still validates actual reports; COS still verifies delivered bytes.
Never run these gates when reading historical completed jobs.
"""
from __future__ import annotations

import json
import math
from typing import Any

REPORT_QUALITY_VERSION = '1.1'
QUALITY_ZERO_COUNTS = (
    'period_label_conflict_count', 'product_count_mismatch_count', 'nan_inf_count',
    'source_value_mismatch_count', 'period_label_mismatch_count', 'metric_label_mismatch_count',
    'cohort_mismatch_count', 'cross_format_value_mismatch_count', 'source_lineage_missing_count',
    'unexplained_cohort_divergence_count', 'extreme_growth_unsafe_count',
    'segment_inventory_mismatch_count', 'price_outlier_unhandled_count',
    'basis_difference_mislabel_count',
)
REGISTRY_ZERO_COUNTS = (
    'conclusion_missing_in_artifacts_count', 'conclusion_unknown_id_count',
    'conclusion_unregistered_count', 'conclusion_suppressed_leak_count',
    'conclusion_text_conflict_count', 'conclusion_ref_missing_count',
    'conclusion_ref_mismatch_count', 'conclusion_ref_ineligible_count',
    'conclusion_display_map_mismatch_count', 'conclusion_marker_missing_count',
)
METRIC_COUNTS = (
    'low_base_metric_count', 'low_base_period_count', 'low_coverage_metric_count',
    'low_coverage_period_count', 'extreme_growth_metric_count',
    'extreme_growth_safely_disclosed_count', 'extreme_growth_unsafe_count',
)


class ReportQualityError(RuntimeError):
    """A final report must not be accepted as completed."""


def _check(condition: bool, field: str) -> None:
    if not condition:
        raise ReportQualityError(f'Hermes 最终选品报告 1.1 契约校验失败：{field}')


def _object(parent: dict, field: str) -> dict:
    value = parent.get(field)
    _check(isinstance(value, dict), field)
    return value


def _count(parent: dict, field: str) -> int:
    value = parent.get(field)
    _check(type(value) is int and value >= 0, field)
    return value


def _strings(parent: dict, field: str) -> list[str]:
    value = parent.get(field)
    _check(isinstance(value, list), field)
    _check(all(isinstance(v, str) and bool(v.strip()) for v in value), field)
    _check(len(set(value)) == len(value), field)
    return value


def _items(parent: dict, field: str) -> list[dict]:
    value = parent.get(field)
    _check(isinstance(value, list) and all(isinstance(v, dict) for v in value), field)
    asins = [v.get('asin') for v in value]
    _strings({'asins': asins}, 'asins')
    return value


def _finite_tree(value: Any) -> None:
    if isinstance(value, float):
        _check(math.isfinite(value), 'NaN/Infinity')
    elif isinstance(value, dict):
        for nested in value.values():
            _finite_tree(nested)
    elif isinstance(value, list):
        for nested in value:
            _finite_tree(nested)


def _same_audit(summary: dict, quality: dict, name: str) -> dict:
    audit = _object(summary, name)
    copy = _object(quality, name)
    # JSON comparison also rejects False==0 and True==1 type substitution.
    _check(json.dumps(audit, sort_keys=True, allow_nan=False) ==
           json.dumps(copy, sort_keys=True, allow_nan=False), f'{name} 双份审计不一致')
    return audit


def _validate_price_audit(summary: dict, quality: dict) -> None:
    price = _object(summary, 'price_outlier_audit')
    _check(price.get('scope') == 'accepted_asins', 'price_outlier_audit.scope')
    accepted = _count(summary, 'accepted_asin_count')
    _check(_count(price, 'accepted_asin_count') == accepted, '价格审核保留范围')
    priced = _count(price, 'accepted_priced_asin_count')
    _check(priced + _count(price, 'accepted_unpriced_asin_count') == accepted, '价格样本数量')
    detected = _items(price, 'items')
    candidates = _items(price, 'excluded_candidates')
    _check(_count(price, 'detected_count') == len(detected) ==
           _count(quality, 'price_outlier_detected_count'), 'price_outlier_detected_count')
    _check(_count(price, 'unhandled_count') == 0, 'price_outlier_audit.unhandled_count')
    _check(_count(price, 'candidate_count') == len(detected) + len(candidates), 'candidate_count')
    detected_ids = {item['asin'] for item in detected}
    candidate_ids = {item['asin'] for item in candidates}
    _check(not detected_ids & candidate_ids, '价格候选重复分类')
    for item in detected:
        _check(item.get('included_in_typical_price_metric') is False, '离群价仍用于典型价格')
    for item in candidates:
        _check(type(item.get('usable_for_price_conclusion')) is bool, 'usable_for_price_conclusion')
    unusable = {v['asin'] for v in candidates if v['usable_for_price_conclusion'] is False}
    excluded = set(_strings(price, 'typical_price_excluded_asins'))
    _check(excluded == detected_ids | unusable, 'typical_price_excluded_asins')
    stats = _object(price, 'listing_price_stats')
    typical = _object(price, 'typical_listing_price')
    _check(stats.get('scope') == typical.get('scope') == 'accepted_asins', '典型价格范围')
    pool = _object(typical, 'pool_check')
    _check(pool.get('reconciles') is True, 'pool_check.reconciles')
    _check(_count(stats, 'n') == priced == _count(pool, 'accepted_priced_asin_count'), '价格池数量')
    _check(_count(pool, 'detected_count') == len(detected), 'pool_check.detected_count')
    _check(_count(pool, 'unusable_candidate_count') == len(unusable), 'pool_check.unusable_candidate_count')
    _check(_count(pool, 'excluded_union_count') == len(excluded), 'pool_check.excluded_union_count')
    _check(_count(typical, 'n') + len(excluded) == priced, '典型价格纳入/排除数量')


def validate_v11_audits(summary: dict[str, Any]) -> None:
    _finite_tree(summary)
    quality = _object(summary, 'report_quality_audit')
    _check(quality.get('contract_version') == REPORT_QUALITY_VERSION, 'contract_version')
    order = _strings(quality, 'canonical_segment_order')
    # summary.segment_order contains numbered sheet names, not display labels.
    _check(bool(order) and len(_strings(summary, 'segment_order')) == len(order), 'summary.segment_order')
    for field in QUALITY_ZERO_COUNTS:
        _check(_count(quality, field) == 0, field)
    for field in ('low_base_brand_count', 'cohort_mix_warning_count'):
        _count(quality, field)  # Disclosed limitations need not be zero.
    coverage = quality.get('visible_metric_lineage_coverage')
    _check(type(coverage) in (int, float) and coverage == 1, 'visible_metric_lineage_coverage')
    _check(type(quality.get('minimum_comparable_asins')) is int, 'minimum_comparable_asins')
    canonical = _count(quality, 'canonical_segment_count')
    _check(canonical == len(order) == _count(quality, 'active_segment_count') +
           _count(quality, 'no_data_segment_count'), '细分数量与顺序')

    outlier = _same_audit(summary, quality, 'outlier_audit')
    for field in ('low_base_count', 'low_coverage_count'):
        _check(_count(outlier, field) <= _count(outlier, 'total_checked_count'), field)
    metrics = _same_audit(summary, quality, 'metric_quality_audit')
    total = _count(metrics, 'total_metric_row_count')
    for field in METRIC_COUNTS:
        _check(_count(metrics, field) == _count(quality, field), field)
        _check(metrics[field] <= total, field)
    for name in ('low_base', 'low_coverage'):
        _check(metrics[f'{name}_period_count'] <= metrics[f'{name}_metric_count'], name)
    _check(metrics['extreme_growth_metric_count'] == metrics['extreme_growth_safely_disclosed_count'],
           '极端增长未完整安全披露')
    # outlier_audit counts reviewed source observations; metric_quality_audit
    # counts rendered metric rows. Do NOT equate their low-base counts.

    registry = _same_audit(summary, quality, 'conclusion_registry_audit')
    _check(registry.get('contract_version') == REPORT_QUALITY_VERSION, 'conclusion_registry_audit.contract_version')
    _check(registry.get('registry_file') == 'output/conclusion_registry.json', 'registry_file')
    _check(set(_strings(registry, 'manifest_files')) == {
        'conclusion_display_markdown.json', 'conclusion_display_segment_sheets.json',
    }, 'manifest_files')
    for field in REGISTRY_ZERO_COUNTS:
        _check(_count(registry, field) == 0, field)
    unique = _count(registry, 'conclusion_registry_count')
    displayed = _count(registry, 'conclusion_displayed_count')
    occurrences = _count(registry, 'conclusion_display_occurrence_count')
    _check(unique > 0 and displayed > 0 and occurrences >= displayed, '结论注册/展示数量')
    _check(unique == displayed + _count(registry, 'conclusion_suppressed_count'), '结论总数与抑制数量')
    _check(displayed == _count(registry, 'conclusion_rewritten_count') +
           _count(registry, 'conclusion_retained_count'), '结论保留/改写数量')
    # The legacy conclusion_eligibility_audit may contain zero references.
    # It is NOT a fallback for the mandatory v1.1 registry audit above.

    base = _count(summary, 'base_asin_count')
    accepted = _count(summary, 'accepted_asin_count')
    removed = _count(summary, 'removed_asin_count')
    _check(accepted > 0 and base == accepted + removed, '审核保留/删除商品数量')
    _check(len(_strings(summary, 'removed_asins')) == removed, 'removed_asins')
    _check(accepted == _count(summary, 'categorized_asin_count') +
           _count(summary, 'unmatched_asin_count'), '已归类/未匹配商品数量')
    _validate_price_audit(summary, quality)

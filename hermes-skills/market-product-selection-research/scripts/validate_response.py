#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any


REQUIRED_KEYS = {
    'schema_version', 'request_id', 'skill', 'status', 'stage', 'progress',
    'assistant_message', 'summary', 'data_quality', 'cleaning_audit',
    'evidence_index', 'artifacts', 'warnings', 'errors', 'needs_input',
}
RAW_MESSAGE = '原始产品市场数据文件已生成，请在右侧下载'
CLEAN_MESSAGE = '请审核当前已清洗完成的表格'
DATA_MESSAGE = '数据汇总表已生成，请下载并人工核对'
SEGMENT_MESSAGE = '请选择或输入您需要的细分市场报告规则'
DATA_REVIEW_REJECTED_STATUS = 'data_review_rejected'
ACTION_CONTRACTS = {
    'collect_raw': ('needs_input', 'raw_data_ready', [('raw_xlsx', 'raw.xlsx')], RAW_MESSAGE),
    'clean_after_raw': ('awaiting_review', 'clean_review', [('cleaned_xlsx', 'cleaned.xlsx')], CLEAN_MESSAGE),
    'build_data_summary': ('awaiting_review', 'data_review', [('review_xlsx', 'review.xlsx')], DATA_MESSAGE),
    'accept_data_review': ('needs_input', 'segmentation_rule_selection', [], SEGMENT_MESSAGE),
    'generate_segment_report': ('completed', 'completed', [('xlsx', 'report.xlsx'), ('report_zip', 'report.zip')], ''),
}
OUTLIER_REVIEW_CONTRACT = ('needs_input', 'outlier_review', [], '离群')
# collect_raw 的分页未完整结局：无 raw_xlsx，禁止进入清洗。
COLLECT_PARTIAL_CONTRACT = (
    'needs_input', 'collect_partial', [],
    '原始数据采集未完整或已达数据源分页上限，已停止于 collect_raw 阶段；'
    '不得继续清洗或生成报告，请修正取数后重试',
)


def walk(value: Any, path: str = '$') -> list[str]:
    errors: list[str] = []
    if isinstance(value, dict):
        for key, nested in value.items():
            if str(key).lower() in {'upload_url', 'download_url', 'local_path', 'source_path', 'stored_path'} and nested:
                errors.append(f'{path}.{key}: forbidden transport field')
            errors.extend(walk(nested, f'{path}.{key}'))
    elif isinstance(value, list):
        for index, nested in enumerate(value):
            errors.extend(walk(nested, f'{path}[{index}]'))
    return errors


def validate_artifact(item: Any, expected_type: str, expected_suffix: str, path: str) -> list[str]:
    if not isinstance(item, dict):
        return [f'{path}: artifact must be an object']
    errors: list[str] = []
    if str(item.get('type') or '').lower() != expected_type:
        errors.append(f'{path}.type: expected {expected_type}')
    if item.get('storage') != 'cos':
        errors.append(f'{path}.storage: must equal cos')
    if not str(item.get('object_key') or '').endswith('/reports/' + expected_suffix):
        errors.append(f'{path}.object_key: must end with /reports/{expected_suffix}')
    if not isinstance(item.get('size_bytes'), int) or item['size_bytes'] <= 0:
        errors.append(f'{path}.size_bytes: must be positive')
    if not re.fullmatch(r'[0-9a-f]{64}', str(item.get('sha256') or '')):
        errors.append(f'{path}.sha256: invalid')
    return errors


def validate(action: str, response: Any, keyword_type: str = 'broad') -> list[str]:
    if not isinstance(response, dict):
        return ['$: response must be a JSON object']
    errors = [f'$.{key}: missing' for key in sorted(REQUIRED_KEYS - response.keys())]
    if response.get('schema_version') != '3.0':
        errors.append('$.schema_version: must equal 3.0')
    if response.get('skill') != 'market-product-selection-research':
        errors.append('$.skill: wrong skill route')

    # collect_raw 结局分派：stage=collect_partial 表示分页未完整，禁止产物
    if action == 'collect_raw' and response.get('stage') == 'collect_partial':
        expected_status, expected_stage, expected_artifacts, message_fragment = COLLECT_PARTIAL_CONTRACT
    elif action == 'collect_raw' and keyword_type == 'exact':
        expected_status, expected_stage, expected_artifacts, message_fragment = (
            'awaiting_review', 'clean_review', [('cleaned_xlsx', 'cleaned.xlsx')], '人工审核'
        )
        summary = response.get('summary')
        audit = summary.get('manual_review_audit') if isinstance(summary, dict) else None
        if not isinstance(audit, dict) or audit.get('automatic_cleaning_applied') is not False or any(
            audit.get(key) is not True for key in ('source_values_preserved', 'asin_order_preserved', 'images_verified')
        ):
            errors.append('$.summary.manual_review_audit: verified source preservation and image audit required')
    elif action == 'accept_data_review' and response.get('stage') == 'data_review':
        expected_status, expected_stage, expected_artifacts, message_fragment = (
            'needs_input', 'data_review', [], ''
        )
    elif action == 'generate_segment_report' and response.get('stage') == 'outlier_review':
        expected_status, expected_stage, expected_artifacts, message_fragment = OUTLIER_REVIEW_CONTRACT
    else:
        expected_status, expected_stage, expected_artifacts, message_fragment = ACTION_CONTRACTS[action]
    if response.get('status') != expected_status:
        errors.append(f'$.status: expected {expected_status}')
    stage = response.get('stage')
    progress = response.get('progress')
    if isinstance(progress, dict) and progress.get('stage'):
        stage = progress['stage']
    if stage != expected_stage:
        errors.append(f'$.stage: expected {expected_stage}')
    if message_fragment and message_fragment not in str(response.get('assistant_message') or ''):
        errors.append('$.assistant_message: required guidance missing')
    if action == 'collect_raw' and response.get('stage') == 'collect_partial':
        summary = response.get('summary')
        if not isinstance(summary, dict) or summary.get('status') != 'partial':
            errors.append('$.summary.status: must be partial when collect_raw ends collect_partial')
        artifacts = response.get('artifacts')
        if not isinstance(artifacts, list) or len(artifacts) != 0:
            errors.append('$.artifacts: collect_partial must return no artifact')
        return errors + walk(response)

    artifacts = response.get('artifacts')
    if not isinstance(artifacts, list):
        errors.append('$.artifacts: must be an array')
    elif len(artifacts) != len(expected_artifacts):
        errors.append(f'$.artifacts: expected exactly {len(expected_artifacts)} artifact(s)')
    else:
        by_type = {str(item.get('type') or '').lower(): item for item in artifacts if isinstance(item, dict)}
        for expected_type, expected_suffix in expected_artifacts:
            errors.extend(validate_artifact(by_type.get(expected_type), expected_type, expected_suffix, f'$.artifacts[{expected_type}]'))

    if action == 'build_data_summary' and response.get('conclusions') not in (None, []):
        errors.append('$.conclusions: must be empty during data review')
    if action == 'accept_data_review':
        summary = response.get('summary') if isinstance(response.get('summary'), dict) else {}
        if expected_stage == 'data_review':
            if summary.get('status') != DATA_REVIEW_REJECTED_STATUS:
                errors.append('$.summary.status: must equal data_review_rejected')
            if '上传' not in str(response.get('assistant_message') or ''):
                errors.append('$.assistant_message: corrected-upload guidance missing')
            if response.get('conclusions') not in (None, []):
                errors.append('$.conclusions: must be empty when data review is rejected')
        else:
            counts = summary.get('review_state_counts')
            if not isinstance(counts, dict) or counts.get('待人工审核') != 0 or counts.get('AI图片识别，待复核') != 0:
                errors.append('$.summary.review_state_counts: both review states must be zero')
    if action == 'generate_segment_report':
        summary = response.get('summary') if isinstance(response.get('summary'), dict) else {}
        audit = summary.get('outlier_audit') if isinstance(summary.get('outlier_audit'), dict) else {}
        if expected_stage == 'outlier_review':
            if not audit.get('unverified_count') and not audit.get('conflict_count'):
                errors.append('$.summary.outlier_audit: unresolved count required')
        else:
            if audit.get('unverified_count') != 0 or audit.get('conflict_count') != 0:
                errors.append('$.summary.outlier_audit: final output requires zero unresolved outliers')
            if not isinstance(summary.get('segment_order'), list):
                errors.append('$.summary.segment_order: required')

    errors.extend(walk(response))
    return errors


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=tuple(ACTION_CONTRACTS))
    parser.add_argument('response_json', type=Path)
    parser.add_argument('--keyword-type', choices=('exact', 'broad'), default='broad')
    args = parser.parse_args()
    response = json.loads(args.response_json.read_text(encoding='utf-8'))
    errors = validate(args.action, response, args.keyword_type)
    print(json.dumps({'valid': not errors, 'errors': errors}, ensure_ascii=False, indent=2))
    return 0 if not errors else 1


if __name__ == '__main__':
    raise SystemExit(main())

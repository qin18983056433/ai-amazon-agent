from __future__ import annotations

import unittest
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.services.market_research_contract import MarketResearchContractError, validate_market_research_result
from app.services.market_research_artifacts import cos_artifact
from app.services.market_research_service import (
    build_product_selection_prompt,
    _failure_stage,
    _job_failure_metadata,
    _structured_failure_metadata,
    _validate_product_selection_result,
    continue_operations_job,
    continue_product_selection_job,
)


def final_result() -> dict:
    counts = {'未上架': 8, '数据源无记录': 9, '待人工审核': 0, 'AI图片识别，待复核': 0}
    return {
        'skill': 'market-operations-research',
        'status': 'completed',
        'summary': {'status_cell_counts': dict(counts)},
        'status_cell_audit': {
            'expected_cells': 44,
            'real_value_cells': 27,
            'blank_cells': 0,
            'status_counts': counts,
        },
        'artifacts': [{'type': 'xlsx'}, {'type': 'md'}],
    }


def product_selection_quality_summary() -> dict:
    path = Path(__file__).parent / 'fixtures' / 'mpsr_v11_response.json'
    return json.loads(path.read_text(encoding='utf-8'))['summary']


class MarketResearchResultContractTests(unittest.TestCase):
    def test_product_selection_final_requires_report_quality_audit(self) -> None:
        summary = product_selection_quality_summary()
        del summary['report_quality_audit']
        with self.assertRaisesRegex(RuntimeError, 'report_quality_audit'):
            _validate_product_selection_result('generate_segment_report', {
                'status': 'completed', 'stage': 'completed', 'summary': summary,
                'artifacts': [{'type': 'xlsx'}, {'type': 'report_zip'}],
            })

    def test_product_selection_final_rejects_segment_order_mismatch(self) -> None:
        summary = product_selection_quality_summary()
        summary['report_quality_audit']['rendered_segment_order'].reverse()
        with self.assertRaisesRegex(RuntimeError, '标准细分顺序'):
            _validate_product_selection_result('generate_segment_report', {
                'status': 'completed', 'stage': 'completed', 'summary': summary,
                'artifacts': [{'type': 'xlsx'}, {'type': 'report_zip'}],
            })

    def test_product_selection_final_rejects_growth_basis_mismatch(self) -> None:
        summary = product_selection_quality_summary()
        summary['report_quality_audit']['row_math_mismatch_count'] = 1
        with self.assertRaisesRegex(RuntimeError, 'row_math_mismatch_count'):
            _validate_product_selection_result('generate_segment_report', {
                'status': 'completed', 'stage': 'completed', 'summary': summary,
                'artifacts': [{'type': 'xlsx'}, {'type': 'report_zip'}],
            })

    def test_product_selection_final_rejects_displayed_unverified_metric(self) -> None:
        summary = product_selection_quality_summary()
        summary['outlier_audit']['displayed_unverified_count'] = 1
        with self.assertRaisesRegex(RuntimeError, '展示未验证指标'):
            _validate_product_selection_result('generate_segment_report', {
                'status': 'completed', 'stage': 'completed', 'summary': summary,
                'artifacts': [{'type': 'xlsx'}, {'type': 'report_zip'}],
            })

    def test_product_selection_prompt_declares_report_quality_contract(self) -> None:
        prompt = build_product_selection_prompt('mr-' + ('a' * 32), {
            'product_name': 'rebar stakes', 'marketplace': 'US',
        })
        self.assertIn('final_report_quality_contract', prompt)
        self.assertIn('low_base_threshold_usd', prompt)
        self.assertIn('不得为了通过验收将 unverified_count 伪报为 0', prompt)

    def test_structured_hermes_failure_keeps_code_retryability_and_message(self) -> None:
        failure = _structured_failure_metadata({
            'status': 'failed',
            'code': 'TOOL_APPROVAL_REQUIRED',
            'retryable': True,
            'errors': ['后台任务触发了需要人工批准的工具操作，已安全停止。'],
        })
        self.assertEqual(failure, (
            'TOOL_APPROVAL_REQUIRED', True,
            '后台任务触发了需要人工批准的工具操作，已安全停止。',
        ))

    def test_unknown_hermes_failure_code_is_not_exposed_as_trusted_code(self) -> None:
        failure = _structured_failure_metadata({
            'status': 'failed', 'code': 'UNTRUSTED_CODE', 'errors': ['failed'],
        })
        self.assertEqual(failure, ('HERMES_TASK_FAILED', False, 'failed'))

    def test_timeout_blocks_duplicate_retry_and_keeps_action_stage(self) -> None:
        job = SimpleNamespace(
            status='failed', research_type='product_selection', result_json={'status': 'awaiting_review'},
            error_message='Hermes-agent connection failed after 1 attempts: timed out',
        )
        self.assertEqual(_job_failure_metadata(job), ('HERMES_TIMEOUT', False))
        self.assertEqual(_failure_stage('build_data_summary', 'failed'), 'building_data_summary')

    def test_cos_artifact_failure_is_retryable_only_for_product_selection(self) -> None:
        error_message = 'COS artifact service HTTP 400: {"detail":"invalid market research object key"}'
        selection_job = SimpleNamespace(
            status='failed', research_type='product_selection', result_json={'status': 'completed'},
            error_message=error_message,
        )
        operations_job = SimpleNamespace(
            status='failed', research_type='operations', result_json={'status': 'completed'},
            error_message=error_message,
        )
        self.assertEqual(_job_failure_metadata(selection_job), ('COS_ARTIFACT_FAILED', True))
        self.assertEqual(_job_failure_metadata(operations_job), ('COS_ARTIFACT_FAILED', False))

        selection_job.error_message = 'COS artifact service connection failed: connection refused'
        self.assertEqual(_job_failure_metadata(selection_job), ('COS_ARTIFACT_FAILED', True))

    def test_operations_failure_is_not_marked_retryable_without_retry_route(self) -> None:
        job = SimpleNamespace(
            status='failed', research_type='operations',
            result_json={'status': 'failed', 'code': 'MCP_TOOL_UNAVAILABLE', 'retryable': True},
            error_message='MCP unavailable',
        )
        self.assertEqual(_job_failure_metadata(job), ('MCP_TOOL_UNAVAILABLE', False))

    def test_product_selection_outlier_review_stops_without_artifacts(self) -> None:
        _validate_product_selection_result('generate_segment_report', {
            'status': 'needs_input', 'stage': 'outlier_review', 'artifacts': [],
            'summary': {'outlier_audit': {'unverified_count': 2, 'conflict_count': 0}},
            'assistant_message': '离群指标缺少可审计历史数据，已停止生成结论。',
        })

    def test_product_selection_final_requires_xlsx_and_report_zip(self) -> None:
        _validate_product_selection_result('generate_segment_report', {
            'status': 'completed', 'stage': 'completed',
            'summary': product_selection_quality_summary(),
            'artifacts': [{'type': 'xlsx'}, {'type': 'report_zip'}],
        })
        with self.assertRaisesRegex(RuntimeError, 'report_zip'):
            _validate_product_selection_result('generate_segment_report', {
                'status': 'completed', 'stage': 'completed',
                'summary': product_selection_quality_summary(),
                'artifacts': [{'type': 'xlsx'}, {'type': 'md'}],
            })

    def test_product_selection_accept_data_review_allows_recoverable_rejection(self) -> None:
        result = {
            'status': 'needs_input', 'stage': 'data_review', 'artifacts': [],
            'assistant_message': '上传文件不属于本任务，请重新上传正确的数据汇总表。',
            'summary': {'status': 'data_review_rejected'},
            'conclusions': None,
        }
        _validate_product_selection_result('accept_data_review', result)

    def test_product_selection_rejection_requires_explicit_status(self) -> None:
        result = {
            'status': 'needs_input', 'stage': 'data_review', 'artifacts': [],
            'assistant_message': '请重新上传正确的数据汇总表。',
            'summary': {},
        }
        with self.assertRaisesRegex(RuntimeError, 'data_review_rejected'):
            _validate_product_selection_result('accept_data_review', result)

    def test_product_selection_can_reupload_after_data_review_rejection(self) -> None:
        job = SimpleNamespace(
            id='mr-selection', research_type='product_selection', status='needs_input', stage='data_review',
            request_json={'product_name': 'rebar stakes', 'workflow_action': 'accept_data_review'},
            result_json={'stage': 'data_review', 'summary': {'status': 'data_review_rejected'}},
            progress_percent=80, error_message=None, finished_at=None,
        )
        db = SimpleNamespace(add=lambda value: None, commit=lambda: None, refresh=lambda value: None)
        reviewed = {
            'file_id': 'mrf-' + ('c' * 32), 'role': 'reviewed_data_summary',
            'original_name': 'reviewed.xlsx', 'inspection': {'pending_review_cells': 0},
        }
        with patch('app.services.market_research_service._executor') as executor:
            continue_product_selection_job(db, job, {'message': '已修改，继续执行', 'input_files': [reviewed]})
        self.assertEqual(job.status, 'queued')
        self.assertEqual(job.request_json['workflow_action'], 'accept_data_review')
        self.assertEqual(job.request_json['input_files'][0]['file_id'], reviewed['file_id'])
        executor.submit.assert_called_once()

    def test_rejected_data_review_keeps_authoritative_review_downloadable(self) -> None:
        artifact = {
            'type': 'review_xlsx', 'storage': 'cos',
            'object_key': 'market-research/mr-selection/reports/review.xlsx',
            'size_bytes': 1024, 'sha256': 'a' * 64,
        }
        job = SimpleNamespace(
            id='mr-selection',
            result_json={
                'status': 'needs_input', 'stage': 'data_review', 'artifacts': [],
                'summary': {'status': 'data_review_rejected'},
            },
            request_json={'previous_result': {'artifacts': [artifact]}},
        )
        self.assertEqual(cos_artifact(job, 'review_xlsx'), artifact)

    def test_failed_job_restores_saved_rejection_without_new_hermes_run(self) -> None:
        job = SimpleNamespace(
            id='mr-selection', research_type='product_selection', status='failed', stage='failed',
            request_json={'product_name': 'rebar stakes', 'workflow_action': 'accept_data_review'},
            result_json={
                'status': 'needs_input', 'stage': 'data_review', 'artifacts': [],
                'assistant_message': '文件不属于本任务，请重新上传正确的数据汇总表。',
                'summary': {'status': 'data_review_rejected'}, 'conclusions': None,
            },
            progress_percent=100, error_message='old contract error', finished_at=object(),
        )
        db = SimpleNamespace(add=lambda value: None, commit=lambda: None, refresh=lambda value: None)
        with patch('app.services.market_research_service._executor') as executor:
            continue_product_selection_job(db, job, {'message': '重试当前阶段', 'input_files': []})
        self.assertEqual((job.status, job.stage, job.progress_percent), ('needs_input', 'data_review', 85))
        self.assertIsNone(job.error_message)
        executor.submit.assert_not_called()

    def test_valid_final_operations_result(self) -> None:
        validate_market_research_result(final_result(), 'operations', 'research_after_review')

    def test_safe_success_alias_is_accepted_as_completed(self) -> None:
        result = final_result()
        result['status'] = 'success'
        validate_market_research_result(result, 'operations', 'research_after_review')

    def test_data_review_requires_one_validated_reviewed_workbook(self) -> None:
        job = SimpleNamespace(
            id='mr-test', research_type='operations', status='awaiting_review', stage='data_review',
            request_json={'product_name': '钢筋钉'}, result_json={'stage': 'data_review'},
            progress_percent=85, error_message=None, finished_at=None,
        )
        db = SimpleNamespace(add=lambda value: None, commit=lambda: None, refresh=lambda value: None)
        with self.assertRaisesRegex(ValueError, '数据汇总'):
            continue_operations_job(db, job, {'message': '已修改，继续生成报告', 'input_files': []})
        pending = {
            'file_id': 'mrf-' + ('b' * 32), 'role': 'reviewed_data_summary',
            'inspection': {'pending_review_cells': 2, 'pending_review_locations': ['C5', 'D10']},
        }
        with self.assertRaisesRegex(ValueError, '已接收文件.*2 个待复核'):
            continue_operations_job(db, job, {'message': '已修改，继续生成报告', 'input_files': [pending]})
        reviewed = {'file_id': 'mrf-' + ('a' * 32), 'role': 'reviewed_data_summary'}
        with patch('app.services.market_research_service._executor') as executor:
            continue_operations_job(db, job, {'message': '已修改，继续生成报告', 'input_files': [reviewed]})
        self.assertEqual(job.request_json['workflow_action'], 'report_after_data_review')
        self.assertTrue(job.request_json['data_review_approved'])
        executor.submit.assert_called_once()

    def test_unknown_status_is_reported_verbatim(self) -> None:
        result = final_result()
        result['status'] = 'mystery_state'
        with self.assertRaisesRegex(MarketResearchContractError, 'mystery_state'):
            validate_market_research_result(result, 'operations', 'research_after_review')

    def test_final_result_rejects_silent_blank(self) -> None:
        result = final_result()
        result['status_cell_audit']['blank_cells'] = 1
        with self.assertRaisesRegex(MarketResearchContractError, '空白单元格'):
            validate_market_research_result(result, 'operations', 'research_after_review')

    def test_final_result_rejects_unreconciled_summary(self) -> None:
        result = final_result()
        result['summary']['status_cell_counts']['数据源无记录'] = 8
        with self.assertRaisesRegex(MarketResearchContractError, '审计不一致'):
            validate_market_research_result(result, 'operations', 'research_after_review')

    def test_final_result_rejects_pending_human_review(self) -> None:
        result = final_result()
        result['status_cell_audit']['status_counts']['待人工审核'] = 1
        result['status_cell_audit']['real_value_cells'] = 26
        result['summary']['status_cell_counts']['待人工审核'] = 1
        with self.assertRaisesRegex(MarketResearchContractError, '尚未完成人工审核'):
            validate_market_research_result(result, 'operations', 'research_after_review')

    def test_cleaning_stage_requires_review_message_and_single_artifact(self) -> None:
        result = {
            'skill': 'market-operations-research',
            'status': 'awaiting_review',
            'assistant_message': '请审核当前已清洗完成的表格，审核通过后继续。',
            'artifacts': [{'type': 'cleaned_xlsx'}],
        }
        validate_market_research_result(result, 'operations', 'clean')

    def test_cleaning_stage_rejects_early_final_artifact(self) -> None:
        result = {
            'skill': 'market-operations-research',
            'status': 'awaiting_review',
            'assistant_message': '请审核当前已清洗完成的表格。',
            'artifacts': [{'type': 'xlsx'}, {'type': 'md'}],
        }
        with self.assertRaises(MarketResearchContractError):
            validate_market_research_result(result, 'operations', 'clean')

    def test_research_with_pending_cells_returns_data_review_workbook(self) -> None:
        counts = {'未上架': 8, '数据源无记录': 9, '待人工审核': 2, 'AI图片识别，待复核': 2}
        result = {
            'skill': 'market-operations-research',
            'status': 'awaiting_review',
            'stage': 'data_review',
            'assistant_message': '请下载并人工核对数据汇总表，修改完成后上传。',
            'summary': {'status_cell_counts': dict(counts)},
            'status_cell_audit': {'expected_cells': 44, 'real_value_cells': 23, 'blank_cells': 0, 'status_counts': counts},
            'artifacts': [{'type': 'review_xlsx'}],
        }
        validate_market_research_result(result, 'operations', 'research_after_review')


if __name__ == '__main__':
    unittest.main()

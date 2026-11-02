from __future__ import annotations

import tempfile
import unittest
import hashlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from openpyxl import Workbook

from app.integrations.market_research_cos import MarketResearchCosError, verify_cos_artifacts
from app.schemas.market_research import OperationsResearchCreate, ProductSelectionResearchContinue, ProductSelectionResearchCreate
from app.services.market_research_artifacts import ArtifactUnavailableError, cos_artifact, ensure_artifact
from app.services.market_research_service import (
    _validate_product_selection_result,
    _is_hermes_intermediate_result,
    build_operations_prompt,
    build_product_selection_prompt,
    continue_product_selection_job,
)
from app.services.market_research_uploads import public_upload_metadata, resolve_job_uploads, save_upload


class MarketResearchUploadTests(unittest.TestCase):
    def test_operations_upload_requires_cleaning_keyword(self) -> None:
        with self.assertRaisesRegex(ValueError, '数据清洗关键词'):
            OperationsResearchCreate(
                product_name='钢筋钉', marketplaces=['US'],
                input_files=[{'file_id': 'mrf-' + ('a' * 32), 'role': 'market_dataset'}],
            )

    def test_csv_upload_is_private_and_resolves_to_hermes_path(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = SimpleNamespace(market_research_hermes_upload_dir='/shared/market-uploads')
            with patch('app.services.market_research_uploads._upload_root', return_value=root), patch(
                'app.services.market_research_uploads.get_settings', return_value=settings
            ):
                metadata = save_upload(7, '类目数据.csv', 'text/csv', 'ASIN,月销量\nB012345678,100\n'.encode(), 'market_dataset')
                public = public_upload_metadata(metadata)
                self.assertNotIn('stored_path', public)
                resolved = resolve_job_uploads(7, [{'file_id': metadata['file_id'], 'role': 'market_dataset'}])
                self.assertTrue(resolved[0]['stored_path'].startswith('/shared/market-uploads/7/'))

    def test_generated_report_is_rejected_as_upload(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'report.xlsx'
            workbook = Workbook()
            workbook.active.title = '说明与口径'
            workbook.create_sheet('市场概览')
            workbook.create_sheet('数据质量')
            workbook.save(path)
            with patch('app.services.market_research_uploads._upload_root', return_value=Path(directory) / 'uploads'):
                with self.assertRaisesRegex(ValueError, '已生成的市场调研报告'):
                    save_upload(1, path.name, '', path.read_bytes(), 'market_dataset')

    def test_reviewed_data_summary_allows_formulas_after_pending_cells_are_resolved(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / '数据汇总.xlsx'
            workbook = Workbook()
            sheet = workbook.active
            sheet.title = '数据汇总'
            headers = ['ASIN', '品牌', '颜色', '形状', '尺寸（inch，英寸）', '直径', '数量（pcs）']
            sheet.append(headers)
            sheet.append(['B012345678', 'AAGUT', 'Green', 'J', 1, '5/16', 16])
            for name in ('品牌', '市场需求', '销售量', '平均单价'):
                workbook.create_sheet(name)
            workbook['市场需求'].append(headers)
            workbook['平均单价']['A1'] = '=1+1'
            workbook.save(path)
            with patch('app.services.market_research_uploads._upload_root', return_value=Path(directory) / 'uploads'):
                metadata = save_upload(1, path.name, '', path.read_bytes(), 'reviewed_data_summary')
            self.assertEqual(metadata['inspection']['pending_review_cells'], 0)

    def test_reviewed_data_summary_upload_reports_remaining_pending_cells(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / '数据汇总.xlsx'
            workbook = Workbook()
            sheet = workbook.active
            sheet.title = '数据汇总'
            headers = ['ASIN', '品牌', '颜色', '形状', '尺寸（inch，英寸）', '直径', '数量（pcs）']
            sheet.append(headers)
            sheet.append(['B012345678', 'AAGUT', '待人工审核', 'J', 1, '5/16', 16])
            for name in ('品牌', '市场需求', '销售量', '平均单价'):
                workbook.create_sheet(name)
            workbook['市场需求'].append(headers)
            workbook.save(path)
            with patch('app.services.market_research_uploads._upload_root', return_value=Path(directory) / 'uploads'):
                metadata = save_upload(1, path.name, '', path.read_bytes(), 'reviewed_data_summary')
            self.assertEqual(metadata['inspection']['pending_review_cells'], 1)
            self.assertEqual(metadata['inspection']['pending_review_locations'], ['C2'])

    def test_reviewed_data_summary_keeps_legacy_operations_size_header_compatible(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / '运营数据汇总.xlsx'
            workbook = Workbook()
            sheet = workbook.active
            sheet.title = '数据汇总'
            headers = ['ASIN', '品牌', '颜色', '形状', '尺寸（ft）', '直径', '数量（pcs）']
            sheet.append(headers)
            sheet.append(['B012345678', 'AAGUT', 'Green', 'J', 1, '5/16', 16])
            for name in ('品牌', '市场需求', '销售量', '平均单价'):
                workbook.create_sheet(name)
            workbook['市场需求'].append(headers)
            workbook.save(path)
            with patch('app.services.market_research_uploads._upload_root', return_value=Path(directory) / 'uploads'):
                metadata = save_upload(1, path.name, '', path.read_bytes(), 'reviewed_data_summary')
            self.assertEqual(metadata['inspection']['data_rows'], 1)

    def test_reviewed_data_summary_rejects_mismatched_market_demand_header(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / '错误数据汇总.xlsx'
            workbook = Workbook()
            sheet = workbook.active
            sheet.title = '数据汇总'
            headers = ['ASIN', '品牌', '颜色', '形状', '尺寸（inch，英寸）', '直径', '数量（pcs）']
            sheet.append(headers)
            sheet.append(['B012345678', 'AAGUT', 'Green', 'J', 12, '5/16', 16])
            for name in ('品牌', '市场需求', '销售量', '平均单价'):
                workbook.create_sheet(name)
            workbook['市场需求'].append(['ASIN', '品牌', '颜色', '形状', '尺寸（ft）', '直径', '数量（pcs）'])
            workbook.save(path)
            with patch('app.services.market_research_uploads._upload_root', return_value=Path(directory) / 'uploads'):
                with self.assertRaisesRegex(ValueError, '市场需求表头与数据汇总不一致'):
                    save_upload(1, path.name, '', path.read_bytes(), 'reviewed_data_summary')


class MarketResearchArtifactTests(unittest.TestCase):
    def _job(self, research_type: str, result_json: dict | None = None) -> SimpleNamespace:
        return SimpleNamespace(
            id=f'mr-{research_type}', research_type=research_type, product_name='草地钉', status='completed',
            created_at='2026-08-27', finished_at='2026-08-27',
            result_json=result_json or {'summary': {'结论': '样本可用'}},
        )

    def test_missing_manifest_never_generates_json_fallback(self) -> None:
        with self.assertRaisesRegex(ArtifactUnavailableError, '没有返回 artifact_manifest'):
            ensure_artifact(self._job('operations'), 'md')

    def test_manifest_uses_verified_shared_mirror_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            mirror = Path(directory)
            task_dir = mirror / 'mr-operations'
            task_dir.mkdir()
            report = task_dir / '草地钉_运营市场调研.md'
            report.write_text('# 中文运营报告\n', encoding='utf-8')
            content = report.read_bytes()
            result = {'artifact_manifest': [{
                'type': 'markdown',
                'local_path': '/home/leping/.hermes/artifacts/mr-operations/草地钉_运营市场调研.md',
                'size_bytes': len(content),
                'sha256': hashlib.sha256(content).hexdigest(),
            }]}
            settings = SimpleNamespace(
                market_research_hermes_artifact_dir='/home/leping/.hermes/artifacts',
                market_research_artifact_mirror_dir=str(mirror),
            )
            with patch('app.services.market_research_artifacts.get_settings', return_value=settings):
                self.assertEqual(ensure_artifact(self._job('operations', result), 'md'), report.resolve())

    def test_cos_manifest_is_resolved_without_exposing_signed_url(self) -> None:
        result = {'artifacts': [{
            'type': 'md',
            'storage': 'cos',
            'object_key': 'market-research/mr-operations/reports/report.md',
            'filename': '中文报告.md',
            'size_bytes': 10,
            'sha256': 'a' * 64,
        }]}
        item = cos_artifact(self._job('operations', result), 'md')
        self.assertIsNotNone(item)
        self.assertNotIn('download_url', item)

    def test_cos_artifacts_take_precedence_over_display_manifest(self) -> None:
        result = {
            'artifact_manifest': [{
                'type': 'markdown',
                'filename': '中文报告.md',
                'size_bytes': 10,
                'sha256': 'a' * 64,
            }],
            'artifacts': [{
                'type': 'md',
                'storage': 'cos',
                'object_key': 'market-research/mr-operations/reports/report.md',
                'filename': '中文报告.md',
                'size_bytes': 10,
                'sha256': 'a' * 64,
            }],
        }
        item = cos_artifact(self._job('operations', result), 'md')
        self.assertIsNotNone(item)
        self.assertEqual(item['storage'], 'cos')


class MarketResearchCosContractTests(unittest.TestCase):
    def test_hermes_progress_snapshot_is_not_treated_as_final_result(self) -> None:
        self.assertTrue(_is_hermes_intermediate_result({'status': 'in_progress'}))
        self.assertTrue(_is_hermes_intermediate_result({'status': 'processing'}))
        self.assertFalse(_is_hermes_intermediate_result({'status': 'awaiting_review'}))

    def test_selection_raw_workbook_manifest_is_verified_separately(self) -> None:
        job_id = 'mr-' + ('a' * 32)
        result = {'artifacts': [{
            'type': 'raw_xlsx', 'storage': 'cos',
            'object_key': f'market-research/{job_id}/reports/raw.xlsx',
            'size_bytes': 20, 'sha256': 'e' * 64,
        }]}
        with patch('app.integrations.market_research_cos._service_post', return_value={'verified': []}) as service_post:
            verify_cos_artifacts(job_id, result, phase='selection_raw')
        self.assertEqual(service_post.call_args.args[0], '/internal/artifacts/verify')

    def test_product_selection_prompt_routes_only_to_selection_skill(self) -> None:
        prompt = build_product_selection_prompt('mr-' + ('a' * 32), {
            'product_name': 'rebar stakes', 'marketplace': 'US', 'keyword': 'rebar stakes',
            'output_formats': ['xlsx', 'md'],
        })
        self.assertIn('"fetch_all_pages": true', prompt)
        self.assertIn('"max_asins_per_market": null', prompt)
        self.assertIn('market-product-selection-research', prompt)
        self.assertIn('禁止改用 market-analysis', prompt)
        self.assertIn('"report_zip"', prompt)

    def test_product_selection_defaults_to_workbook_and_markdown_zip(self) -> None:
        payload = ProductSelectionResearchCreate(product_name='rebar stakes', keyword='rebar stakes')
        self.assertEqual(payload.output_formats, ['xlsx', 'report_zip'])

    def test_product_selection_partial_collection_contract_and_retry(self) -> None:
        message = (
            '原始数据采集未完整或已达数据源分页上限，已停止于 collect_raw 阶段；'
            '不得继续清洗或生成报告，请修正取数后重试'
        )
        _validate_product_selection_result('collect_raw', {
            'status': 'needs_input', 'stage': 'collect_partial', 'assistant_message': message,
            'summary': {'status': 'partial'}, 'artifacts': [],
        })

        class FakeDb:
            def add(self, _job): pass
            def commit(self): pass
            def refresh(self, _job): pass

        job = SimpleNamespace(
            id='mr-' + ('b' * 32), research_type='product_selection', status='needs_input',
            stage='collect_partial', request_json={'product_name': 'rebar stakes'},
            result_json={'summary': {'status': 'partial'}}, progress_percent=10,
            error_message=None, finished_at=None,
        )
        with patch('app.services.market_research_service._executor.submit'):
            continued = continue_product_selection_job(FakeDb(), job, {'message': '重试采集'})
        self.assertEqual(continued.request_json['workflow_action'], 'collect_raw')
        self.assertEqual(continued.stage, 'queued_for_collection_retry')

    def test_confirmed_failed_data_summary_can_retry_without_replacing_previous_result(self) -> None:
        class FakeDb:
            def add(self, _job): pass
            def commit(self): pass
            def refresh(self, _job): pass

        previous = {'artifacts': [{'type': 'cleaned_xlsx'}]}
        job = SimpleNamespace(
            id='mr-' + ('c' * 32), research_type='product_selection', status='failed', stage='failed',
            request_json={'workflow_action': 'build_data_summary', 'previous_result': previous,
                          'hermes_execution': {'state': 'failed', 'run_id': 'run_' + 'a' * 32}},
            result_json={'status': 'in_progress'}, progress_percent=100,
            error_message='contract failure', finished_at='2026-09-04',
        )
        with patch('app.services.market_research_service._executor.submit'):
            continued = continue_product_selection_job(FakeDb(), job, {'message': '重试当前阶段'})
        self.assertEqual(continued.stage, 'queued_for_data_summary_retry')
        self.assertEqual(continued.request_json['workflow_action'], 'build_data_summary')
        self.assertEqual(continued.request_json['previous_result'], previous)

    def test_product_selection_continue_schema_supports_segmentation(self) -> None:
        payload = ProductSelectionResearchContinue(segmentation_rule_title=' 钢筋钉细分规则 ')
        self.assertEqual(payload.segmentation_rule_title, '钢筋钉细分规则')
    def test_cleaned_workbook_manifest_is_verified_separately(self) -> None:
        job_id = 'mr-' + ('a' * 32)
        result = {'artifacts': [{
            'type': 'cleaned_xlsx', 'storage': 'cos',
            'object_key': f'market-research/{job_id}/reports/cleaned.xlsx',
            'size_bytes': 20, 'sha256': 'd' * 64,
        }]}
        with patch('app.integrations.market_research_cos._service_post', return_value={'verified': []}) as service_post:
            verify_cos_artifacts(job_id, result, phase='clean')
        self.assertEqual(service_post.call_args.args[0], '/internal/artifacts/verify')

    def test_verified_cos_manifest_calls_private_service(self) -> None:
        job_id = 'mr-' + ('a' * 32)
        result = {'artifacts': [
            {
                'type': 'xlsx', 'storage': 'cos',
                'object_key': f'market-research/{job_id}/reports/report.xlsx',
                'size_bytes': 20, 'sha256': 'b' * 64,
            },
            {
                'type': 'md', 'storage': 'cos',
                'object_key': f'market-research/{job_id}/reports/report.md',
                'size_bytes': 10, 'sha256': 'c' * 64,
            },
        ]}
        with patch('app.integrations.market_research_cos._service_post', return_value={'verified': []}) as service_post:
            verify_cos_artifacts(job_id, result, phase='research')
        self.assertEqual(service_post.call_args.args[0], '/internal/artifacts/verify')

    def test_selection_final_zip_manifest_is_verified(self) -> None:
        job_id = 'mr-' + ('a' * 32)
        result = {'artifacts': [
            {
                'type': 'xlsx', 'storage': 'cos',
                'object_key': f'market-research/{job_id}/reports/report.xlsx',
                'size_bytes': 20, 'sha256': 'b' * 64,
            },
            {
                'type': 'report_zip', 'storage': 'cos',
                'object_key': f'market-research/{job_id}/reports/report.zip',
                'size_bytes': 10, 'sha256': 'c' * 64,
            },
        ]}
        with patch('app.integrations.market_research_cos._service_post', return_value={'verified': []}) as service_post:
            verify_cos_artifacts(job_id, result, phase='final')
        self.assertEqual(service_post.call_args.args[0], '/internal/artifacts/verify')

    def test_data_review_manifest_is_verified_separately(self) -> None:
        job_id = 'mr-' + ('a' * 32)
        result = {'artifacts': [{
            'type': 'review_xlsx', 'storage': 'cos',
            'object_key': f'market-research/{job_id}/reports/review.xlsx',
            'size_bytes': 20, 'sha256': 'e' * 64,
        }]}
        with patch('app.integrations.market_research_cos._service_post', return_value={'verified': []}) as service_post:
            verify_cos_artifacts(job_id, result, phase='data_review')
        self.assertEqual(service_post.call_args.args[0], '/internal/artifacts/verify')

    def test_cos_manifest_rejects_local_path(self) -> None:
        job_id = 'mr-' + ('a' * 32)
        result = {'artifacts': [
            {
                'type': 'xlsx', 'storage': 'cos', 'local_path': '/tmp/report.xlsx',
                'object_key': f'market-research/{job_id}/reports/report.xlsx',
                'size_bytes': 20, 'sha256': 'b' * 64,
            },
            {
                'type': 'md', 'storage': 'cos',
                'object_key': f'market-research/{job_id}/reports/report.md',
                'size_bytes': 10, 'sha256': 'c' * 64,
            },
        ]}
        with self.assertRaises(MarketResearchCosError):
            verify_cos_artifacts(job_id, result)

    def test_prompt_never_exposes_backend_source_path(self) -> None:
        prompt = build_operations_prompt('mr-' + ('a' * 32), {
            'product_name': '草地钉',
            'marketplaces': ['US'],
            'input_files': [{
                'file_id': 'mrf-' + ('b' * 32),
                'source_path': r'C:\\private\\source.xlsx',
                'download_url': 'https://cos.example/signed',
            }],
            'artifact_upload_targets': [],
        })
        self.assertNotIn('source_path', prompt)
        self.assertNotIn(r'C:\\private', prompt)
        self.assertIn('download_url', prompt)
        self.assertIn('"action": "clean"', prompt)
        self.assertIn('两个人工审核门', prompt)
        self.assertIn('data_review_approved=true', prompt)


if __name__ == '__main__':
    unittest.main()

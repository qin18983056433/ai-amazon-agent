from __future__ import annotations

import tempfile
import unittest
import hashlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from openpyxl import Workbook

from app.integrations.market_research_cos import MarketResearchCosError, verify_cos_artifacts
from app.schemas.market_research import OperationsResearchCreate
from app.services.market_research_artifacts import ArtifactUnavailableError, cos_artifact, ensure_artifact
from app.services.market_research_service import build_operations_prompt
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
            verify_cos_artifacts(job_id, result)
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
        self.assertIn('未收到 review_approved=true 不得执行后续分析', prompt)


if __name__ == '__main__':
    unittest.main()

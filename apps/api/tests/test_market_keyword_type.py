from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from openpyxl import Workbook, load_workbook
from PIL import Image
from pydantic import ValidationError

from app.schemas.market_research import ProductSelectionResearchCreate
from app.services.market_research_service import (
    _validate_product_selection_result, build_product_selection_prompt,
    continue_product_selection_job, COLLECT_PARTIAL_MESSAGE,
    run_job, _apply_hermes_result,
)


SCRIPTS = Path(__file__).resolve().parents[3] / 'hermes-skills/market-product-selection-research/scripts'


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class KeywordWorkflowTests(unittest.TestCase):
    def exact_result(self):
        return {
            'status': 'awaiting_review', 'stage': 'clean_review',
            'assistant_message': '请下载含图片的表格，人工审核后上传审核文件',
            'artifacts': [{'type': 'cleaned_xlsx'}],
            'summary': {'manual_review_audit': {
                'automatic_cleaning_applied': False, 'source_values_preserved': True,
                'asin_order_preserved': True, 'images_verified': True,
            }},
        }

    def test_schema_defaults_old_requests_to_broad_and_rejects_other_values(self):
        self.assertEqual(ProductSelectionResearchCreate(product_name='rebar', keyword='rebar').keyword_type, 'broad')
        with self.assertRaises(ValidationError):
            ProductSelectionResearchCreate(product_name='rebar', keyword='rebar', keyword_type='other')

    def test_exact_requires_images_and_source_preservation_broad_cannot_skip_cleaning(self):
        result = self.exact_result()
        _validate_product_selection_result('collect_raw', result, 'exact')
        with self.assertRaises(RuntimeError):
            _validate_product_selection_result('collect_raw', result, 'broad')
        for field in result['summary']['manual_review_audit']:
            mutated = copy.deepcopy(result)
            mutated['summary']['manual_review_audit'][field] = None
            with self.subTest(field=field), self.assertRaises(RuntimeError):
                _validate_product_selection_result('collect_raw', mutated, 'exact')
        with self.assertRaises(RuntimeError):
            _validate_product_selection_result('collect_raw', {
                'status': 'needs_input', 'stage': 'raw_data_ready', 'artifacts': [{'type': 'raw_xlsx'}],
            }, 'exact')

    def test_partial_is_still_blocked_in_both_modes(self):
        for mode in ('exact', 'broad'):
            result = {'status': 'needs_input', 'stage': 'collect_partial', 'summary': {'status': 'partial'},
                      'artifacts': [], 'assistant_message': COLLECT_PARTIAL_MESSAGE}
            _validate_product_selection_result('collect_raw', result, mode)
            result['artifacts'] = [{'type': 'cleaned_xlsx'}]
            with self.assertRaises(RuntimeError):
                _validate_product_selection_result('collect_raw', result, mode)

    def test_prompt_carries_workflow_choice_without_changing_provider_matching(self):
        for mode in ('exact', 'broad'):
            prompt = build_product_selection_prompt('mr-test', {
                'product_name': 'rebar', 'marketplace': 'US', 'keyword_type': mode,
            })
            self.assertIn(f'"keyword_type": "{mode}"', prompt)
            self.assertIn('prepare_manual_review.py', prompt)
            self.assertIn('不改变 SellerSprite matchType=3', prompt)

    def test_exact_review_upload_advances_only_after_human_submission(self):
        job = SimpleNamespace(id='mr-test', research_type='product_selection', status='awaiting_review',
                              stage='clean_review', request_json={'keyword_type': 'exact'}, result_json={})
        with self.assertRaises(ValueError):
            continue_product_selection_job(None, job, {'input_files': []})
        with patch('app.services.market_research_service._commit_and_submit', side_effect=lambda db, j: j):
            result = continue_product_selection_job(None, job, {'input_files': [
                {'file_id': 'reviewed', 'role': 'reviewed_cleaned'},
            ]})
        self.assertEqual(result.request_json['workflow_action'], 'build_data_summary')
        self.assertEqual(result.request_json['keyword_type'], 'exact')

    def test_async_submission_uses_cleaned_upload_target_for_exact_only(self):
        for mode, phase in (('exact', 'selection_clean'), ('broad', 'selection_raw')):
            with self.subTest(mode=mode):
                job = SimpleNamespace(id='mr-test', research_type='product_selection', product_name='rebar',
                                      status='queued', progress_percent=0,
                                      request_json={'product_name': 'rebar', 'marketplace': 'US', 'keyword_type': mode})
                db = MagicMock()
                db.query.return_value.filter.return_value.with_for_update.return_value.first.return_value = job
                settings = SimpleNamespace(market_research_cos_enabled=True, market_research_async_runs_enabled=True)
                with patch('app.services.market_research_service.SessionLocal', return_value=db), \
                     patch('app.services.market_research_service.get_settings', return_value=settings), \
                     patch('app.services.market_research_service.prepare_cos_transport', return_value=([], [])) as transport, \
                     patch('app.services.market_research_service.submit_market_run') as submit:
                    run_job(job.id)
                self.assertEqual(transport.call_args.kwargs['phase'], phase)
                self.assertEqual(submit.call_args.args[-2:], ('collect_raw', phase))

    def test_exact_result_stops_at_review_and_verifies_cleaned_artifact(self):
        job = SimpleNamespace(id='mr-test', research_type='product_selection', request_json={'keyword_type': 'exact'})
        settings = SimpleNamespace(market_research_cos_enabled=True)
        with patch('app.services.market_research_service.get_settings', return_value=settings), \
             patch('app.services.market_research_service.verify_cos_artifacts') as verify:
            _apply_hermes_result(MagicMock(), job, self.exact_result(), 'collect_raw', 'selection_clean')
        self.assertEqual(job.status, 'awaiting_review')
        self.assertEqual(job.stage, 'clean_review')
        self.assertIsNone(job.finished_at)
        self.assertEqual(verify.call_args.kwargs['phase'], 'selection_clean')

    def test_skill_response_validator_requires_explicit_exact_mode(self):
        validator = load_script('validate_response')
        result = self.exact_result()
        result.update({key: [] for key in ('data_quality', 'cleaning_audit', 'evidence_index', 'warnings', 'errors', 'needs_input')})
        result.update(schema_version='3.0', request_id='mr-test', skill='market-product-selection-research',
                      progress={'stage': 'clean_review'})
        result['artifacts'] = [{'type': 'cleaned_xlsx', 'storage': 'cos', 'size_bytes': 100,
                                'object_key': 'market-research/mr-test/reports/cleaned.xlsx', 'sha256': 'a' * 64}]
        self.assertEqual(validator.validate('collect_raw', result, 'exact'), [])
        self.assertTrue(validator.validate('collect_raw', result))


class ManualReviewWorkbookTests(unittest.TestCase):
    def test_real_embedding_keeps_all_rows_values_and_reports_missing_images(self):
        prepare = load_script('prepare_manual_review')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            raw, staged, output, cache = root / 'raw.xlsx', root / 'staged.xlsx', root / 'cleaned.xlsx', root / 'cache'
            book = Workbook()
            sheet = book.active
            sheet.title = '原始市场数据'
            sheet.append(['序号', '图片', 'ASIN', '商品主图URL', '商品标题', '月销量'])
            url = 'https://example.invalid/product.jpg'
            sheet.append([1, None, 'B000000001', url, 'unrelated title retained', 0])
            sheet.append([2, None, 'B000000002', None, 'another product retained', -1])
            book.save(raw)
            cache.mkdir()
            Image.new('RGB', (32, 32), 'orange').save(cache / 'B000000001.jpg')
            (cache / 'B000000001.json').write_text(json.dumps({'url_sha256': hashlib.sha256(url.encode()).hexdigest()}))
            prepare.prepare(raw, staged)
            proc = subprocess.run([sys.executable, str(SCRIPTS / 'embed_cleaned_images.py'), '--input', str(staged),
                                   '--output', str(output), '--cache-dir', str(cache)], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            audit = prepare.verify(raw, output)
            self.assertEqual(audit['review_rows'], 2)
            self.assertEqual(audit['embedded_images'], 1)
            self.assertEqual(audit['image_failures'], [{'row': 3, 'reason': '无图片URL'}])
            changed = load_workbook(output)
            changed['清洗结果']['F2'] = 99
            changed.save(output)
            with self.assertRaisesRegex(ValueError, 'source value changed'):
                prepare.verify(raw, output)

    def test_url_only_workbook_is_rejected(self):
        prepare = load_script('prepare_manual_review')
        with tempfile.TemporaryDirectory() as directory:
            raw, output = Path(directory) / 'raw.xlsx', Path(directory) / 'cleaned.xlsx'
            book = Workbook()
            sheet = book.active
            sheet.title = '原始市场数据'
            sheet.append(['图片', 'ASIN', '商品主图URL', '图片状态'])
            sheet.append([None, 'B000000001', 'https://example.invalid/image.jpg', '下载失败：timeout'])
            book.save(raw)
            prepare.prepare(raw, output)
            with self.assertRaisesRegex(ValueError, 'no embedded images'):
                prepare.verify(raw, output)

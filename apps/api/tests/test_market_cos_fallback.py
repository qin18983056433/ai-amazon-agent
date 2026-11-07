import hashlib
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, MagicMock

from app.services import market_research_artifacts as artifacts
from app.services.market_research_segments import parse_segment_mapping_from_xlsx


class CosFallbackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.payload = b'report-data'
        self.item = {'type': 'xlsx', 'storage': 'cos',
                     'object_key': 'market-research/job1/reports/report.xlsx',
                     'size_bytes': len(self.payload), 'sha256': hashlib.sha256(self.payload).hexdigest()}
        self.job = SimpleNamespace(id='job1', result_json={'artifacts': [self.item]})
        self.settings = SimpleNamespace(market_research_artifact_mirror_dir=self.tmp.name,
                                        market_research_cos_request_timeout_seconds=30)

    def download(self, chunks=None):
        response = MagicMock()
        response.__enter__.return_value = response
        response.status_code = 200
        response.iter_content.return_value = chunks if chunks is not None else [self.payload]
        with patch.object(artifacts, 'get_settings', return_value=self.settings), \
             patch('app.integrations.market_research_cos.create_cos_download_url', return_value='https://example.invalid/report'), \
             patch('requests.get', return_value=response) as get:
            path = artifacts._download_from_cos(self.job, 'xlsx')
        return path, get

    def test_verified_download(self):
        path, get = self.download()
        self.assertEqual(path.read_bytes(), self.payload)
        self.assertTrue(get.call_args.kwargs['stream'])
        self.assertFalse(get.call_args.kwargs['allow_redirects'])

    def test_wrong_task_never_requested(self):
        self.item['object_key'] = 'market-research/other/reports/report.xlsx'
        path, get = self.download()
        self.assertIsNone(path)
        get.assert_not_called()

    def test_sha_required(self):
        self.item.pop('sha256')
        path, get = self.download()
        self.assertIsNone(path)
        get.assert_not_called()

    def test_wrong_hash_and_oversize_leave_no_partial(self):
        for chunks in ([b'wrong-bytes'], [self.payload, b'extra']):
            with self.subTest(chunks=chunks):
                path, _ = self.download(chunks)
                self.assertIsNone(path)
                self.assertEqual(list(Path(self.tmp.name).rglob('*.part')), [])

    def test_invalid_size(self):
        self.item['size_bytes'] = 'invalid'
        path, get = self.download()
        self.assertIsNone(path)
        get.assert_not_called()

    def test_size_cap(self):
        self.item['size_bytes'] = 257 * 1024 * 1024
        path, get = self.download()
        self.assertIsNone(path)
        get.assert_not_called()


class SegmentMappingTests(unittest.TestCase):
    def workbook(self, rows):
        from openpyxl import Workbook
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / 'report.xlsx'
        wb = Workbook()
        for row in rows:
            wb.active.append(row)
        wb.save(path)
        wb.close()
        return path

    def test_mapping(self):
        path = self.workbook([['title'], ['ASIN', '细分市场'], ['B012345678', 'Segment A']])
        segments, mapping = parse_segment_mapping_from_xlsx(path)
        self.assertEqual(segments, ['Segment A'])
        self.assertEqual(mapping['B012345678']['segment'], 'Segment A')

    def test_conflicting_assignment_rejected(self):
        path = self.workbook([['ASIN', '细分市场'], ['B012345678', 'A'], ['B012345678', 'B']])
        with self.assertRaises(ValueError):
            parse_segment_mapping_from_xlsx(path)

    def test_no_detail_table(self):
        with self.assertRaises(ValueError):
            parse_segment_mapping_from_xlsx(self.workbook([['ASIN'], ['B012345678']]))

#!/usr/bin/env python3
"""Reproducible, credential-free COS envelope contract checks for this skill."""

from __future__ import annotations

import importlib.util
import re
import unittest
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parent
VALIDATOR_PATH = SCRIPT_DIR / 'validate_response.py'


def load_validator():
    spec = importlib.util.spec_from_file_location('market_operations_validate_response', VALIDATOR_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f'Cannot load validator: {VALIDATOR_PATH}')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def artifact(kind: str, object_key: str) -> dict:
    return {
        'type': kind,
        'storage': 'cos',
        'object_key': object_key,
        'size_bytes': 1,
        'sha256': 'a' * 64,
    }


class CosTransferContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.validator = load_validator()
        self.job_id = 'mr-' + ('a' * 32)

    def test_job_id_and_object_key_are_isolated(self) -> None:
        self.assertRegex(self.job_id, r'^mr-[0-9a-f]{32}$')
        keys = {
            f'market-research/{self.job_id}/reports/cleaned.xlsx',
            f'market-research/{self.job_id}/reports/review.xlsx',
            f'market-research/{self.job_id}/reports/report.xlsx',
            f'market-research/{self.job_id}/reports/report.md',
        }
        self.assertEqual(len(keys), 4)
        self.assertTrue(all(re.fullmatch(r'market-research/mr-[0-9a-f]{32}/reports/[^/]+', key) for key in keys))

    def test_cleaned_artifact_contract(self) -> None:
        errors = self.validator.validate_artifact(
            artifact('cleaned_xlsx', f'market-research/{self.job_id}/reports/cleaned.xlsx'),
            'cleaned_xlsx',
            '$.artifacts[0]',
        )
        self.assertEqual(errors, [])

    def test_final_artifact_contract(self) -> None:
        xlsx = artifact('xlsx', f'market-research/{self.job_id}/reports/report.xlsx')
        md = artifact('md', f'market-research/{self.job_id}/reports/report.md')
        self.assertEqual(self.validator.validate_artifact(xlsx, 'xlsx', '$.artifacts[xlsx]'), [])
        self.assertEqual(self.validator.validate_artifact(md, 'md', '$.artifacts[md]'), [])

    def test_data_review_artifact_contract(self) -> None:
        review = artifact('review_xlsx', f'market-research/{self.job_id}/reports/review.xlsx')
        self.assertEqual(self.validator.validate_artifact(review, 'review_xlsx', '$.artifacts[review_xlsx]'), [])

    def test_signed_urls_and_paths_are_rejected(self) -> None:
        for forbidden in ('upload_url', 'download_url', 'local_path', 'source_path', 'stored_path'):
            self.assertTrue(self.validator.walk({forbidden: 'secret-or-path'}))

    def test_sha256_must_be_lowercase_hex(self) -> None:
        item = artifact('xlsx', f'market-research/{self.job_id}/reports/report.xlsx')
        item['sha256'] = 'A' * 64
        self.assertTrue(self.validator.validate_artifact(item, 'xlsx', '$.artifacts[xlsx]'))


if __name__ == '__main__':
    unittest.main()

from __future__ import annotations

import os
import unittest

from fastapi import HTTPException

os.environ.setdefault("TENCENT_COS_SECRET_ID", "test-secret-id")
os.environ.setdefault("TENCENT_COS_SECRET_KEY", "test-secret-key")
os.environ.setdefault("TENCENT_COS_BUCKET", "image-bucket")
os.environ.setdefault("TENCENT_COS_PUBLIC_BASE_URL", "https://image-bucket.example.com")
os.environ.setdefault("MARKET_RESEARCH_COS_BUCKET", "private-report-bucket")
os.environ.setdefault("INTERNAL_API_TOKEN", "test-internal-token")

from app import (  # noqa: E402
    ImagePresignRequest,
    ImageVerifyRequest,
    _require_internal_api,
    _require_internal_token,
    _validate_image_key,
    _validate_market_research_key,
    presign_image_upload,
    verify_image_upload,
)
from unittest.mock import patch


class CosUploadServiceContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.job_id = "mr-" + ("a" * 32)

    def test_accepts_supported_market_research_keys(self) -> None:
        keys = (
            f"market-research/{self.job_id}/reports/raw.xlsx",
            f"market-research/{self.job_id}/reports/cleaned.xlsx",
            f"market-research/{self.job_id}/reports/review.xlsx",
            f"market-research/{self.job_id}/reports/report.xlsx",
            f"market-research/{self.job_id}/reports/report.md",
            f"market-research/{self.job_id}/reports/report.zip",
            f"market-research/{self.job_id}/inputs/mrf-{'b' * 32}.xlsx",
        )
        for key in keys:
            with self.subTest(key=key):
                self.assertEqual(_validate_market_research_key(key), key)

    def test_rejects_path_escape_and_unknown_report(self) -> None:
        keys = (
            f"market-research/{self.job_id}/reports/raw.md",
            f"market-research/{self.job_id}/reports/raw.xls",
            f"market-research/{self.job_id}/reports/RAW.xlsx",
            f"market-research/{self.job_id}/reports/raw.zip",
            f"market-research/{self.job_id}/reports/other.zip",
            f"market-research/{self.job_id}/reports/report.ZIP",
            f"market-research/{self.job_id}/reports/../secret.xlsx",
            f"market-research/{self.job_id}/reports/../raw.xlsx",
            f"market-research/{self.job_id}/reports/sub/raw.xlsx",
            f"market-research/{self.job_id}/reports/other.xlsx",
            "market-research/not-a-job/reports/report.xlsx",
            f"wrong-prefix/{self.job_id}/reports/raw.xlsx",
            f"market-research/{self.job_id}/reports/%2e%2e/raw.xlsx",
            f"market-research/{self.job_id}\\reports\\..\\raw.xlsx",
            f"/market-research/{self.job_id}/reports/raw.xlsx",
        )
        for key in keys:
            with self.subTest(key=key), self.assertRaises(HTTPException):
                _validate_market_research_key(key)

    def test_internal_api_requires_matching_token(self) -> None:
        for authorization in (None, "", "Bearer wrong-token"):
            with self.subTest(authorization=authorization), self.assertRaises(HTTPException) as context:
                _require_internal_api(authorization)
            self.assertEqual(context.exception.status_code, 401)
        _require_internal_api("Bearer test-internal-token")

    def test_image_key_is_strictly_scoped(self) -> None:
        valid = f"input-images/2026/09/07/{'a' * 32}.png"
        self.assertEqual(_validate_image_key(valid), valid)
        invalid = (
            f"input-images/2026/09/07/{'a' * 32}.exe",
            f"input-images/2026/09/07/../{'a' * 32}.png",
            f"input-images/2026/09/07/sub/{'a' * 32}.png",
            f"wrong/2026/09/07/{'a' * 32}.png",
            f"input-images\\2026\\09\\07\\{'a' * 32}.png",
        )
        for key in invalid:
            with self.subTest(key=key), self.assertRaises(HTTPException):
                _validate_image_key(key)

    def test_image_internal_api_uses_token_without_private_report_bucket_requirement(self) -> None:
        _require_internal_token('Bearer test-internal-token')
        with self.assertRaises(HTTPException) as context:
            _require_internal_token('Bearer wrong')
        self.assertEqual(context.exception.status_code, 401)

    @patch('app.client.get_presigned_url', return_value='https://cos.example.com/signed')
    def test_presign_generates_server_owned_key(self, signer) -> None:
        result = presign_image_upload(
            ImagePresignRequest(filename='参考图.png', content_type='image/png', size_bytes=1024),
            'Bearer test-internal-token',
        )
        self.assertRegex(result['object_key'], r'^input-images/\d{4}/\d{2}/\d{2}/[0-9a-f]{32}\.png$')
        self.assertEqual(result['headers'], {'Content-Type': 'image/png'})
        self.assertEqual(signer.call_args.kwargs['Method'], 'PUT')

    @patch('app.client.head_object', return_value={'Content-Length': '1024', 'Content-Type': 'image/png', 'ETag': '"etag"'})
    def test_verify_requires_exact_size_and_type(self, _head) -> None:
        key = f"input-images/2026/09/07/{'a' * 32}.png"
        result = verify_image_upload(
            ImageVerifyRequest(object_key=key, content_type='image/png', size_bytes=1024),
            'Bearer test-internal-token',
        )
        self.assertEqual(result['size_bytes'], 1024)
        self.assertTrue(result['public_url'].endswith(key))
        with patch('app.client.head_object', return_value={'Content-Length': '12', 'Content-Type': 'image/png'}):
            with self.assertRaises(HTTPException) as context:
                verify_image_upload(ImageVerifyRequest(object_key=key, content_type='image/png', size_bytes=1024), 'Bearer test-internal-token')
            self.assertEqual(context.exception.status_code, 409)


if __name__ == "__main__":
    unittest.main()

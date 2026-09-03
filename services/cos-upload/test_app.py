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

from app import _require_internal_api, _validate_market_research_key  # noqa: E402


class CosUploadServiceContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.job_id = "mr-" + ("a" * 32)

    def test_accepts_supported_market_research_keys(self) -> None:
        keys = (
            f"market-research/{self.job_id}/reports/cleaned.xlsx",
            f"market-research/{self.job_id}/reports/review.xlsx",
            f"market-research/{self.job_id}/reports/report.xlsx",
            f"market-research/{self.job_id}/reports/report.md",
            f"market-research/{self.job_id}/inputs/mrf-{'b' * 32}.xlsx",
        )
        for key in keys:
            with self.subTest(key=key):
                self.assertEqual(_validate_market_research_key(key), key)

    def test_rejects_path_escape_and_unknown_report(self) -> None:
        keys = (
            f"market-research/{self.job_id}/reports/../secret.xlsx",
            f"market-research/{self.job_id}/reports/other.xlsx",
            "market-research/not-a-job/reports/report.xlsx",
        )
        for key in keys:
            with self.subTest(key=key), self.assertRaises(HTTPException):
                _validate_market_research_key(key)

    def test_internal_api_requires_matching_token(self) -> None:
        with self.assertRaises(HTTPException) as context:
            _require_internal_api("Bearer wrong-token")
        self.assertEqual(context.exception.status_code, 401)
        _require_internal_api("Bearer test-internal-token")


if __name__ == "__main__":
    unittest.main()

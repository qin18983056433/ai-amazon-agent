from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.services.market_research_service import recover_incomplete_jobs


class MarketResearchRecoveryTests(unittest.TestCase):
    @patch('app.services.market_research_service._executor')
    @patch('app.services.market_research_service.SessionLocal')
    def test_marks_incomplete_jobs_failed_without_resubmitting(self, session_factory: MagicMock, executor: MagicMock) -> None:
        job = SimpleNamespace(
            id='mr-test',
            status='running',
            stage='hermes_research',
            error_message='stale error',
            finished_at='stale timestamp',
        )
        db = session_factory.return_value
        db.query.return_value.filter.return_value.all.return_value = [job]

        recovered = recover_incomplete_jobs()

        self.assertEqual(recovered, 1)
        self.assertEqual(job.status, 'failed')
        self.assertEqual(job.stage, 'interrupted')
        self.assertEqual(job.progress_percent, 100)
        self.assertIn('不会自动重新排队', job.error_message)
        self.assertIsNotNone(job.finished_at)
        db.commit.assert_called_once_with()
        db.close.assert_called_once_with()
        executor.submit.assert_not_called()

    @patch('app.services.market_research_service._executor')
    @patch('app.services.market_research_service.SessionLocal')
    def test_does_nothing_when_no_jobs_need_recovery(self, session_factory: MagicMock, executor: MagicMock) -> None:
        db = session_factory.return_value
        db.query.return_value.filter.return_value.all.return_value = []

        recovered = recover_incomplete_jobs()

        self.assertEqual(recovered, 0)
        db.commit.assert_not_called()
        db.close.assert_called_once_with()
        executor.submit.assert_not_called()


if __name__ == '__main__':
    unittest.main()

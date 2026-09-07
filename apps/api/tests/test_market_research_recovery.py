from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.services.market_research_service import recover_incomplete_jobs


class MarketResearchRecoveryTests(unittest.TestCase):
    @patch('app.services.market_research_service._executor')
    @patch('app.services.market_research_service.SessionLocal')
    def test_requeues_and_submits_incomplete_jobs(self, session_factory: MagicMock, executor: MagicMock) -> None:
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
        self.assertEqual(job.status, 'queued')
        self.assertEqual(job.stage, 'recovery_queued')
        self.assertIsNone(job.error_message)
        self.assertIsNone(job.finished_at)
        db.commit.assert_called_once_with()
        db.close.assert_called_once_with()
        executor.submit.assert_called_once()
        self.assertEqual(executor.submit.call_args.args[1], 'mr-test')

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

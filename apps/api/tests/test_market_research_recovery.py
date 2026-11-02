from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.services.market_research_service import recover_incomplete_jobs


class MarketResearchRecoveryTests(unittest.TestCase):
    @patch('app.services.market_research_service._executor')
    @patch('app.services.market_research_service.SessionLocal')
    def test_blocks_legacy_incomplete_jobs_without_requeue(self, session_factory: MagicMock, executor: MagicMock) -> None:
        job = SimpleNamespace(
            id='mr-test',
            status='running',
            stage='hermes_research',
            error_message='stale error',
            finished_at='stale timestamp',
        )
        db = session_factory.return_value
        db.query.return_value.filter.return_value.with_for_update.return_value.all.return_value = [job]

        recovered = recover_incomplete_jobs()

        self.assertEqual(recovered, 0)
        self.assertEqual(job.status, 'failed')
        self.assertEqual(job.stage, 'hermes_research')
        self.assertIn('未重新排队', job.error_message)
        self.assertEqual(job.request_json['hermes_execution']['state'], 'unknown')
        db.commit.assert_called_once_with()
        db.close.assert_called_once_with()
        executor.submit.assert_not_called()

    @patch('app.services.market_research_service._executor')
    @patch('app.services.market_research_service.SessionLocal')
    def test_does_nothing_when_no_jobs_need_recovery(self, session_factory: MagicMock, executor: MagicMock) -> None:
        db = session_factory.return_value
        db.query.return_value.filter.return_value.with_for_update.return_value.all.return_value = []

        recovered = recover_incomplete_jobs()

        self.assertEqual(recovered, 0)
        db.commit.assert_not_called()
        db.close.assert_called_once_with()
        executor.submit.assert_not_called()

    @patch('app.services.market_research_service.start_polling')
    @patch('app.services.market_research_service._executor')
    @patch('app.services.market_research_service.SessionLocal')
    def test_known_run_resumes_polling_not_submission(self, factory, executor, poller):
        marker = {'transport': 'runs', 'run_id': 'run_' + 'a' * 32, 'state': 'running'}
        job = SimpleNamespace(id='mr-test', status='running', stage='building_data_summary',
                              request_json={'hermes_execution': marker}, error_message=None)
        db = factory.return_value
        db.query.return_value.filter.return_value.with_for_update.return_value.all.return_value = [job]
        self.assertEqual(recover_incomplete_jobs(), 1)
        self.assertEqual(job.request_json['hermes_execution'], marker)
        self.assertEqual(job.status, 'running')
        executor.submit.assert_not_called()
        poller.assert_called_once()


if __name__ == '__main__':
    unittest.main()

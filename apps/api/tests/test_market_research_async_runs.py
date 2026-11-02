from __future__ import annotations

import json
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from urllib.error import URLError
from unittest.mock import MagicMock, patch

from app.integrations.hermes_runs import HermesRunError, read_run, submit_run
from app.services import market_research_execution as runs
from app.services.market_research_service import (
    _job_failure_metadata, continue_product_selection_job, run_job, _apply_hermes_result,
)

JOB = 'mr-' + 'a' * 32
RUN = 'run_' + 'b' * 32


def job_fixture():
    return SimpleNamespace(
        id=JOB, research_type='product_selection', status='running', stage='building_data_summary',
        progress_percent=62, started_at=None, finished_at=None, error_message=None,
        result_json={'status': 'awaiting_review', 'stage': 'clean_review'},
        request_json={'product_name': 'test', 'marketplace': 'US', 'workflow_action': 'build_data_summary',
                      'hermes_execution': {'transport': 'runs', 'run_id': RUN, 'session_id': 'session-test',
                                           'attempt_id': 'attempt-test', 'state': 'running',
                                           'action': 'build_data_summary', 'cos_phase': 'selection_data_review'}},
    )


def fake_db(job):
    db = MagicMock()
    db.query.return_value.filter.return_value.with_for_update.return_value.first.return_value = job
    db.query.return_value.filter.return_value.first.return_value = job
    return db


class RunsTransportTests(unittest.TestCase):
    @patch('app.integrations.hermes_runs.build_opener')
    def test_submit_timeout_is_uncertain_and_never_retried(self, build):
        build.return_value.open.side_effect = URLError(TimeoutError('timeout'))
        with self.assertRaises(HermesRunError) as raised:
            submit_run('test', 'session')
        self.assertTrue(raised.exception.uncertain)
        self.assertEqual(build.return_value.open.call_count, 1)

    @patch('app.integrations.hermes_runs.build_opener')
    def test_explicit_refusal_is_safe_to_manually_retry(self, build):
        build.return_value.open.side_effect = URLError(ConnectionRefusedError(111, 'refused'))
        with self.assertRaises(HermesRunError) as raised:
            submit_run('test', 'session')
        self.assertFalse(raised.exception.uncertain)
        self.assertEqual(build.return_value.open.call_count, 1)

    @patch('app.integrations.hermes_runs._request', return_value={'status': 'started'})
    def test_missing_run_id_is_not_resubmitted(self, request):
        with self.assertRaises(HermesRunError) as raised:
            submit_run('test', 'session')
        self.assertTrue(raised.exception.uncertain)
        request.assert_called_once()

    @patch('app.integrations.hermes_runs._request')
    def test_invalid_run_id_cannot_become_a_url(self, request):
        with self.assertRaises(HermesRunError):
            read_run('../../other')
        request.assert_not_called()

    @patch('app.integrations.hermes_runs._request', return_value={'run_id': 'other'})
    def test_mismatched_run_id_rejected(self, request):
        with self.assertRaises(HermesRunError):
            read_run(RUN)


class RunsLifecycleTests(unittest.TestCase):
    def poll(self, job, state=None, error=None, consume=None):
        db = fake_db(job)
        with ExitStack() as stack:
            stack.enter_context(patch.object(runs, 'SessionLocal', return_value=db))
            read = stack.enter_context(patch.object(runs, 'read_run', return_value=state, side_effect=error))
            submit = stack.enter_context(patch.object(runs, 'submit_run'))
            apply = stack.enter_context(patch('app.services.market_research_service._apply_hermes_result', side_effect=consume))
            stack.enter_context(patch.object(runs, 'logger'))
            runs.poll_market_run(job.id)
        submit.assert_not_called()
        return db, read, apply

    def test_acknowledgement_is_persisted_before_polling(self):
        job = job_fixture()
        job.request_json.pop('hermes_execution')
        db = fake_db(job)
        def submit(prompt, session):
            self.assertEqual(runs.execution(job)['state'], 'submitting')
            self.assertGreaterEqual(db.commit.call_count, 1)
            return RUN
        with patch.object(runs, 'submit_run', side_effect=submit), patch.object(runs, 'start_polling') as start:
            runs.submit_market_run(db, job, 'prompt', 'build_data_summary', 'selection_data_review')
        self.assertEqual(runs.execution(job)['run_id'], RUN)
        self.assertEqual(runs.execution(job)['state'], 'running')
        start.assert_called_once()

    def test_lost_submission_acknowledgement_leaves_unknown_marker(self):
        job = job_fixture()
        with patch.object(runs, 'submit_run', side_effect=HermesRunError('timeout', uncertain=True)):
            with self.assertRaises(HermesRunError):
                runs.submit_market_run(fake_db(job), job, 'prompt', 'build_data_summary', 'selection_data_review')
        self.assertEqual(runs.execution(job)['state'], 'unknown')
        job.status = 'failed'
        self.assertEqual(_job_failure_metadata(job), ('HERMES_STATE_UNKNOWN', False))

    def test_query_timeout_preserves_task_cache_and_progress(self):
        job = job_fixture()
        prior = job.result_json
        _, read, apply = self.poll(job, error=HermesRunError('timeout'))
        self.assertEqual(job.status, 'running')
        self.assertEqual(job.progress_percent, 62)
        self.assertIs(job.result_json, prior)
        self.assertEqual(runs.execution(job)['run_id'], RUN)
        apply.assert_not_called()

    def test_more_than_30_minutes_running_is_not_failure(self):
        job = job_fixture()
        runs.execution(job)
        job.request_json['hermes_execution']['submitted_at'] = '2000-01-01T00:00:00+00:00'
        self.poll(job, {'run_id': RUN, 'session_id': 'session-test', 'status': 'running'})
        self.assertEqual(job.status, 'running')
        self.assertIsNone(job.finished_at)

    def test_missing_remote_record_blocks_retry(self):
        job = job_fixture()
        self.poll(job, error=HermesRunError('404', missing=True))
        self.assertEqual(_job_failure_metadata(job), ('HERMES_STATE_UNKNOWN', False))

    def test_waiting_for_approval_is_visible_and_not_auto_approved(self):
        job = job_fixture()
        self.poll(job, {'session_id': 'session-test', 'status': 'waiting_for_approval'})
        self.assertEqual(job.status, 'running')
        self.assertIn('审批', runs.execution(job)['note'])

    def test_cancelled_wrapper_does_not_prove_children_have_stopped(self):
        job = job_fixture()
        self.poll(job, {'session_id': 'session-test', 'status': 'cancelled'})
        self.assertEqual(_job_failure_metadata(job), ('HERMES_STATE_UNKNOWN', False))

    def test_success_goes_through_original_contract_and_cos_consumer(self):
        job = job_fixture()
        value = {'request_id': JOB, 'status': 'awaiting_review', 'stage': 'data_review'}
        _, _, apply = self.poll(job, {'session_id': 'session-test', 'status': 'completed', 'output': json.dumps(value)})
        self.assertEqual(apply.call_args.args[2], value)
        self.assertEqual(apply.call_args.kwargs, {'hold_lock': True})

    def test_other_job_response_cannot_complete(self):
        job = job_fixture()
        _, _, apply = self.poll(job, {'session_id': 'session-test', 'status': 'completed',
                                     'output': {'request_id': 'mr-other', 'status': 'completed'}})
        apply.assert_not_called()
        self.assertEqual(job.status, 'failed')
        self.assertFalse(_job_failure_metadata(job)[1])

    def test_other_session_cannot_complete(self):
        job = job_fixture()
        _, _, apply = self.poll(job, {'session_id': 'other', 'status': 'completed'})
        apply.assert_not_called()
        self.assertEqual(job.status, 'failed')

    def test_invalid_json_cannot_complete(self):
        job = job_fixture()
        _, _, apply = self.poll(job, {'session_id': 'session-test', 'status': 'completed', 'output': 'not json'})
        apply.assert_not_called()
        self.assertEqual(job.status, 'failed')

    def test_cos_failure_never_completes_or_resubmits(self):
        job = job_fixture()
        value = {'request_id': JOB, 'status': 'awaiting_review', 'artifacts': []}
        self.poll(job, {'session_id': 'session-test', 'status': 'completed', 'output': value},
                  consume=RuntimeError('COS failed'))
        self.assertEqual(job.status, 'failed')
        self.assertEqual(job.result_json, value)
        self.assertFalse(_job_failure_metadata(job)[1])

    def test_stale_poller_does_not_touch_advanced_job(self):
        job = job_fixture()
        job.status = 'awaiting_review'
        _, read, apply = self.poll(job)
        read.assert_not_called()
        apply.assert_not_called()

    def test_legacy_timeout_post_is_rejected_server_side(self):
        job = job_fixture()
        job.request_json.pop('hermes_execution')
        job.status = 'failed'
        job.error_message = 'Hermes-agent connection failed after 1 attempts: timed out'
        with patch('app.services.market_research_service._executor') as executor:
            with self.assertRaisesRegex(ValueError, '禁止重复提交'):
                continue_product_selection_job(fake_db(job), job, {'message': '重试'})
        executor.submit.assert_not_called()

    def test_previous_retryable_failure_cannot_override_new_timeout(self):
        job = job_fixture()
        job.request_json.pop('hermes_execution')
        job.status = 'failed'
        job.error_message = 'Hermes-agent connection failed after 1 attempts: timed out'
        job.result_json = {'status': 'failed', 'code': 'MCP_TOOL_UNAVAILABLE', 'retryable': True}
        self.assertEqual(_job_failure_metadata(job), ('HERMES_TIMEOUT', False))

    def test_legacy_cos_retry_only_revalidates_saved_response(self):
        job = job_fixture()
        job.request_json.pop('hermes_execution')
        job.status = 'failed'
        job.error_message = 'COS artifact service timed out'
        job.result_json = {'status': 'awaiting_review', 'stage': 'data_review', 'artifacts': [{'type': 'review_xlsx'}]}
        with patch('app.services.market_research_service._apply_hermes_result') as consume, \
             patch('app.services.market_research_service._executor') as executor:
            continue_product_selection_job(fake_db(job), job, {'message': '重试'})
        consume.assert_called_once()
        executor.submit.assert_not_called()

    def test_duplicate_worker_does_not_submit_twice(self):
        job = job_fixture()
        job.status = 'queued'
        job.request_json.pop('hermes_execution')
        settings = SimpleNamespace(market_research_cos_enabled=False, market_research_async_runs_enabled=True)
        with patch('app.services.market_research_service.SessionLocal', return_value=fake_db(job)), \
             patch('app.services.market_research_service.get_settings', return_value=settings), \
             patch('app.services.market_research_service.submit_market_run') as submit, \
             patch('app.services.market_research_service.call_hermes_agent_json') as legacy:
            run_job(job.id)
            run_job(job.id)
        submit.assert_called_once()
        legacy.assert_not_called()

    def test_actual_consumer_retains_cos_verification_gate(self):
        job = job_fixture()
        value = {'request_id': JOB, 'status': 'awaiting_review', 'stage': 'data_review',
                 'artifacts': [{'type': 'review_xlsx'}]}
        with patch('app.services.market_research_service.get_settings', return_value=SimpleNamespace(market_research_cos_enabled=True)), \
             patch('app.services.market_research_service._validate_product_selection_result') as validate, \
             patch('app.services.market_research_service.verify_cos_artifacts') as verify:
            _apply_hermes_result(fake_db(job), job, value, 'build_data_summary', 'selection_data_review', hold_lock=True)
        validate.assert_called_once()
        verify.assert_called_once_with(JOB, value, phase='selection_data_review')
        self.assertEqual((job.status, job.stage), ('awaiting_review', 'data_review'))


if __name__ == '__main__':
    unittest.main()

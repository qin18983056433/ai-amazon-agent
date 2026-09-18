import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.schemas.image_workspace import ImageJobCreate
from app.services.flux_image_jobs import create_pending_flux_job, recover_incomplete_flux_jobs


class FluxImageJobTests(unittest.TestCase):
    def test_pending_job_is_persisted_before_generation(self):
        db = MagicMock()
        user = SimpleNamespace(id=7)
        payload = ImageJobCreate(
            prompt='test prompt',
            images=['https://example.com/reference.png'],
            size='1024x1024',
            model='FLUX2',
            flux_job_id='flux-test-id',
            n=2,
        )

        job = create_pending_flux_job(db, user, payload)

        self.assertEqual(job.status, 'queued')
        self.assertEqual(job.task_id_primary, 'flux-test-id')
        self.assertEqual(job.output_images_json, '[]')
        self.assertFalse(job.storage_persisted)
        db.add.assert_called_once_with(job)
        db.commit.assert_called_once()

    def test_pending_job_requires_client_job_id(self):
        db = MagicMock()
        user = SimpleNamespace(id=7)
        payload = ImageJobCreate(prompt='test prompt', model='FLUX2', flux_job_id=None)

        with self.assertRaisesRegex(ValueError, 'job_id'):
            create_pending_flux_job(db, user, payload)

        db.add.assert_not_called()

    @patch('app.services.flux_image_jobs.SessionLocal')
    def test_restart_cancels_incomplete_jobs_without_resubmitting(self, session_local):
        jobs = [
            SimpleNamespace(status='queued', error_message=None),
            SimpleNamespace(status='running', error_message=None),
        ]
        db = MagicMock()
        db.query.return_value.filter.return_value.all.return_value = jobs
        session_local.return_value = db

        count = recover_incomplete_flux_jobs()

        self.assertEqual(count, 2)
        self.assertEqual([job.status for job in jobs], ['cancelled', 'cancelled'])
        self.assertTrue(all('不会自动重新排队' in job.error_message for job in jobs))
        db.commit.assert_called_once()
        db.close.assert_called_once()


if __name__ == '__main__':
    unittest.main()

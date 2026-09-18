from __future__ import annotations

import unittest
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.services.image_quota import consume_gpt_image_2_quota, ensure_gpt_image_2_quota, get_gpt_image_2_quota
from app.schemas.image_workspace import ImageJobCreate
from app.services.image_generation import generate_image_job


class ImageQuotaTests(unittest.TestCase):
    @patch('app.services.image_quota.get_or_create_usage')
    def test_regular_user_receives_50_image_limit(self, get_usage):
        get_usage.return_value = SimpleNamespace(used_count=7, counting_mode='images')
        quota = get_gpt_image_2_quota(MagicMock(), SimpleNamespace(id=1, username='other', is_superuser=False))
        self.assertEqual(quota['monthly_limit'], 50)
        self.assertEqual(quota['used_count'], 7)
        self.assertEqual(quota['remaining_count'], 43)

    @patch('app.services.image_quota.get_or_create_usage')
    def test_priority_users_receive_100_image_limit_case_insensitively(self, get_usage):
        get_usage.return_value = SimpleNamespace(used_count=12, counting_mode='images')
        for username in ('hxx', 'YSY', 'lcrzxh'):
            with self.subTest(username=username):
                quota = get_gpt_image_2_quota(MagicMock(), SimpleNamespace(id=1, username=username, is_superuser=False))
                self.assertEqual(quota['monthly_limit'], 100)
                self.assertEqual(quota['remaining_count'], 88)

    def test_admin_is_unlimited(self):
        quota = get_gpt_image_2_quota(MagicMock(), SimpleNamespace(id=1, username='admin', is_superuser=True))
        self.assertTrue(quota['unlimited'])
        self.assertIsNone(quota['monthly_limit'])

    @patch('app.services.image_quota.get_or_create_usage')
    def test_admin_configured_user_limit_overrides_username_default(self, get_usage):
        get_usage.return_value = SimpleNamespace(used_count=8, counting_mode='images')
        user = SimpleNamespace(id=1, username='other', is_superuser=False, gpt_image_2_monthly_limit=120)
        quota = get_gpt_image_2_quota(MagicMock(), user)
        self.assertEqual(quota['monthly_limit'], 120)
        self.assertEqual(quota['remaining_count'], 112)

    @patch('app.services.image_quota.get_gpt_image_2_quota')
    def test_requested_count_cannot_exceed_remaining_images(self, get_quota):
        get_quota.return_value = {'remaining_count': 2, 'unlimited': False}
        with self.assertRaisesRegex(ValueError, '仅剩 2 张'):
            ensure_gpt_image_2_quota(MagicMock(), SimpleNamespace(is_superuser=False), requested_count=3)

    @patch('app.services.image_quota.get_or_create_usage')
    def test_consumes_actual_generated_image_count(self, get_usage):
        usage = SimpleNamespace(used_count=9)
        get_usage.return_value = usage
        db = MagicMock()
        consume_gpt_image_2_quota(db, SimpleNamespace(id=1, is_superuser=False), generated_count=3)
        self.assertEqual(usage.used_count, 12)
        db.add.assert_called_once_with(usage)

    @patch('app.services.image_generation._archive_image_job_to_nas', return_value=(False, 'disabled', None, 0))
    @patch('app.services.image_generation._persist_images_with_retry')
    @patch('app.services.image_generation.consume_gpt_image_2_quota')
    @patch('app.services.image_generation.ensure_gpt_image_2_quota')
    @patch('app.services.image_generation.call_image_agent')
    def test_generation_charges_fallback_by_actual_return_count(
        self,
        call_agent,
        ensure_quota,
        consume_quota,
        persist_images,
        _archive,
    ):
        urls = ['https://example.com/1.png', 'https://example.com/2.png']
        call_agent.return_value = json.dumps({'image_urls': urls, 'model': 'gpt-image-2-dev'})
        persist_images.return_value = (urls, True, 0, None)
        db = MagicMock()
        user = SimpleNamespace(id=7, username='user', is_superuser=False)

        generate_image_job(db, user, ImageJobCreate(prompt='test', n=3, model='gpt-image-2'))

        ensure_quota.assert_called_once_with(db, user, 3)
        consume_quota.assert_called_once_with(db, user, 2)


if __name__ == '__main__':
    unittest.main()

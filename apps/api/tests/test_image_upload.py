from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi import HTTPException

from app.api.v1.endpoints.image import complete_reference_image, presign_reference_image
from app.integrations.image_upload import upload_image_bytes
from app.schemas.image_agent import ImageDirectUploadComplete, ImageDirectUploadCreate


class ImageUploadTests(unittest.TestCase):
    @patch('app.integrations.image_upload.requests.post')
    def test_upload_uses_standard_file_multipart_field(self, post: Mock) -> None:
        response = Mock()
        response.json.return_value = {'image_url': 'https://example.com/test.png'}
        response.raise_for_status.return_value = None
        post.return_value = response

        result = upload_image_bytes('测试图片.png', b'png-data', 'image/png')

        self.assertEqual(result, 'https://example.com/test.png')
        self.assertEqual(post.call_args.kwargs['files']['file'], ('测试图片.png', b'png-data', 'image/png'))

    @patch('app.api.v1.endpoints.image.create_direct_upload')
    @patch('app.api.v1.endpoints.image.get_settings')
    def test_direct_ticket_contains_user_bound_short_lived_token(self, settings, create) -> None:
        settings.return_value = SimpleNamespace(
            image_direct_upload_max_size_mb=20,
            image_direct_upload_ttl_seconds=600,
            secret_key='test-secret',
        )
        create.return_value = {
            'object_key': 'input-images/2026/09/07/' + ('a' * 32) + '.png',
            'upload_url': 'https://cos.example.com/signed',
            'headers': {'Content-Type': 'image/png'},
            'expires_at': '2026-09-07T12:00:00Z',
        }
        ticket = presign_reference_image(
            ImageDirectUploadCreate(filename='test.png', content_type='image/png', size_bytes=123),
            SimpleNamespace(id=7),
        )
        self.assertEqual(ticket.upload_url, 'https://cos.example.com/signed')
        self.assertGreater(len(ticket.upload_token), 20)

    @patch('app.api.v1.endpoints.image.verify_direct_upload')
    @patch('app.api.v1.endpoints.image.get_settings')
    @patch('app.api.v1.endpoints.image.create_direct_upload')
    def test_complete_rejects_another_user_ticket(self, create, settings, verify) -> None:
        settings.return_value = SimpleNamespace(
            image_direct_upload_max_size_mb=20,
            image_direct_upload_ttl_seconds=600,
            secret_key='test-secret',
        )
        create.return_value = {
            'object_key': 'input-images/2026/09/07/' + ('a' * 32) + '.png',
            'upload_url': 'https://cos.example.com/signed',
            'headers': {'Content-Type': 'image/png'},
        }
        ticket = presign_reference_image(
            ImageDirectUploadCreate(filename='test.png', content_type='image/png', size_bytes=123),
            SimpleNamespace(id=7),
        )
        with self.assertRaises(HTTPException) as context:
            complete_reference_image(ImageDirectUploadComplete(upload_token=ticket.upload_token), SimpleNamespace(id=8))
        self.assertEqual(context.exception.status_code, 403)
        verify.assert_not_called()

    @patch('app.api.v1.endpoints.image.verify_direct_upload')
    @patch('app.api.v1.endpoints.image.get_settings')
    @patch('app.api.v1.endpoints.image.create_direct_upload')
    def test_complete_verifies_object_before_returning_url(self, create, settings, verify) -> None:
        settings.return_value = SimpleNamespace(
            image_direct_upload_max_size_mb=20,
            image_direct_upload_ttl_seconds=600,
            secret_key='test-secret',
        )
        create.return_value = {
            'object_key': 'input-images/2026/09/07/' + ('a' * 32) + '.png',
            'upload_url': 'https://cos.example.com/signed',
            'headers': {'Content-Type': 'image/png'},
        }
        verify.return_value = {'public_url': 'https://cdn.example.com/test.png'}
        ticket = presign_reference_image(
            ImageDirectUploadCreate(filename='test.png', content_type='image/png', size_bytes=123),
            SimpleNamespace(id=7),
        )
        result = complete_reference_image(ImageDirectUploadComplete(upload_token=ticket.upload_token), SimpleNamespace(id=7))
        self.assertEqual(result.url, 'https://cdn.example.com/test.png')
        verify.assert_called_once()


if __name__ == '__main__':
    unittest.main()

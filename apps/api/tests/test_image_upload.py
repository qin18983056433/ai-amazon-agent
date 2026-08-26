from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

from app.integrations.image_upload import upload_image_bytes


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


if __name__ == '__main__':
    unittest.main()

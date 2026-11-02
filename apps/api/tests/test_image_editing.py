from __future__ import annotations

import unittest
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi import HTTPException
from PIL import Image

from app.schemas.image_workspace import ImageJobCreate
from app.services.image_editing import (
    ImageEditValidationError,
    ValidatedImageEdit,
    composite_generated_output,
    validate_image_edit_urls,
)
from app.services.image_generation import _persist_edited_images_with_retry, generate_image_job


def image_bytes(mode: str, size: tuple[int, int], color: tuple[int, ...], image_format: str = 'PNG') -> bytes:
    image = Image.new(mode, size, color)
    buffer = BytesIO()
    image.save(buffer, format=image_format)
    return buffer.getvalue()


class ImageEditingTests(unittest.TestCase):
    @patch('app.services.image_editing._download_limited')
    def test_validates_same_format_size_and_alpha(self, download) -> None:
        source = image_bytes('RGBA', (4, 4), (255, 0, 0, 255))
        mask_image = Image.new('RGBA', (4, 4), (255, 255, 255, 255))
        mask_image.putpixel((0, 0), (255, 255, 255, 0))
        mask_buffer = BytesIO()
        mask_image.save(mask_buffer, format='PNG')
        download.side_effect = [source, mask_buffer.getvalue()]

        result = validate_image_edit_urls('https://example.com/source.png', 'https://example.com/mask.png', 10)

        self.assertEqual((result.width, result.height), (4, 4))
        self.assertEqual(result.source_format, 'PNG')
        self.assertEqual(result.mask_alpha.getpixel((0, 0)), 0)
        self.assertEqual(result.mask_alpha.getpixel((1, 1)), 255)

    @patch('app.services.image_editing._download_limited')
    def test_rejects_mismatched_dimensions(self, download) -> None:
        download.side_effect = [
            image_bytes('RGBA', (4, 4), (0, 0, 0, 255)),
            image_bytes('RGBA', (5, 4), (255, 255, 255, 0)),
        ]
        with self.assertRaisesRegex(ImageEditValidationError, '尺寸必须一致'):
            validate_image_edit_urls('https://example.com/source.png', 'https://example.com/mask.png', 10)

    @patch('app.services.image_editing._download_limited')
    def test_rejects_mask_without_alpha(self, download) -> None:
        download.side_effect = [
            image_bytes('RGBA', (4, 4), (0, 0, 0, 255)),
            image_bytes('RGB', (4, 4), (255, 255, 255)),
        ]
        with self.assertRaisesRegex(ImageEditValidationError, 'Alpha'):
            validate_image_edit_urls('https://example.com/source.png', 'https://example.com/mask.png', 10)

    @patch('app.services.image_generation.upload_image_bytes')
    @patch('app.services.image_generation.download_generated_output')
    def test_inpaint_persistence_applies_mask_composite(self, download, upload) -> None:
        source = Image.new('RGBA', (2, 1), (255, 0, 0, 255))
        mask = Image.new('L', (2, 1), 0)
        mask.putpixel((0, 0), 255)
        edit = ValidatedImageEdit(source, mask, 2, 1, 'PNG', 'source', 'mask')
        upstream_bytes = image_bytes('RGBA', (2, 1), (0, 0, 255, 255))
        download.return_value = upstream_bytes
        upload.return_value = 'https://example.com/final.png'

        urls, persisted, retries, error = _persist_edited_images_with_retry(
            ['https://upstream.example.com/raw.png'],
            7,
            edit,
            'inpaint',
        )

        self.assertEqual(urls, ['https://example.com/final.png'])
        self.assertTrue(persisted)
        self.assertEqual(retries, 0)
        self.assertIsNone(error)
        uploaded_bytes = upload.call_args.args[1]
        self.assertNotEqual(uploaded_bytes, upstream_bytes)
        self.assertEqual(upload.call_args.args[2], 'image/png')
        with Image.open(BytesIO(uploaded_bytes)) as result:
            rgba = result.convert('RGBA')
            self.assertEqual(rgba.getpixel((0, 0)), (255, 0, 0, 255))
            self.assertEqual(rgba.getpixel((1, 0)), (0, 0, 255, 255))

    def test_inpaint_composite_feathers_mask_edge(self) -> None:
        source = Image.new('RGBA', (256, 256), (255, 0, 0, 255))
        mask = Image.new('L', (256, 256), 0)
        mask.paste(255, (0, 0, 128, 256))
        edit = ValidatedImageEdit(source, mask, 256, 256, 'PNG', 'source', 'mask')
        generated = image_bytes('RGBA', (256, 256), (0, 0, 255, 255))

        output = composite_generated_output(generated, edit)
        with Image.open(BytesIO(output)) as result:
            rgba = result.convert('RGBA')
            self.assertEqual(rgba.getpixel((32, 128)), (255, 0, 0, 255))
            self.assertEqual(rgba.getpixel((160, 128)), (0, 0, 255, 255))
            transition = rgba.getpixel((124, 128))
            self.assertGreater(transition[0], 0)
            self.assertGreater(transition[2], 0)

    @patch('app.services.image_generation.upload_image_bytes')
    @patch('app.services.image_generation.download_generated_output')
    def test_outpaint_persistence_keeps_validated_upstream_bytes_exactly(self, download, upload) -> None:
        source = Image.new('RGBA', (2, 1), (255, 0, 0, 255))
        mask = Image.new('L', (2, 1), 0)
        mask.putpixel((0, 0), 255)
        edit = ValidatedImageEdit(source, mask, 2, 1, 'PNG', 'source', 'mask')
        upstream_bytes = image_bytes('RGBA', (2, 1), (0, 0, 255, 255))
        download.return_value = upstream_bytes
        upload.return_value = 'https://example.com/final.png'

        urls, persisted, retries, error = _persist_edited_images_with_retry(
            ['https://upstream.example.com/raw.png'],
            7,
            edit,
            'outpaint',
        )

        self.assertEqual(urls, ['https://example.com/final.png'])
        self.assertTrue(persisted)
        self.assertEqual(retries, 0)
        self.assertIsNone(error)
        self.assertEqual(upload.call_args.args[1], upstream_bytes)
        self.assertEqual(upload.call_args.args[2], 'image/png')

    @patch('app.services.image_generation.upload_image_bytes')
    @patch('app.services.image_generation.download_generated_output')
    def test_outpaint_rejects_wrong_sized_upstream_output(self, download, upload) -> None:
        edit = ValidatedImageEdit(
            Image.new('RGBA', (2, 2), (255, 0, 0, 255)),
            Image.new('L', (2, 2), 0),
            2,
            2,
            'PNG',
            'source',
            'mask',
        )
        download.return_value = image_bytes('RGBA', (3, 2), (0, 0, 255, 255))

        urls, persisted, _retries, error = _persist_edited_images_with_retry(
            ['https://upstream.example.com/raw.png'],
            7,
            edit,
            'outpaint',
        )

        self.assertEqual(urls, [])
        self.assertFalse(persisted)
        self.assertIn('尺寸', str(error))
        upload.assert_not_called()

    @patch('app.services.image_generation.download_generated_output')
    def test_inpaint_rejects_wrong_sized_upstream_output(self, download) -> None:
        edit = ValidatedImageEdit(
            Image.new('RGBA', (2, 2), (255, 0, 0, 255)),
            Image.new('L', (2, 2), 0),
            2,
            2,
            'PNG',
            'source',
            'mask',
        )
        download.return_value = image_bytes('RGBA', (3, 2), (0, 0, 255, 255))

        urls, persisted, _retries, error = _persist_edited_images_with_retry(
            ['https://upstream.example.com/raw.png'],
            7,
            edit,
        )

        self.assertEqual(urls, [])
        self.assertFalse(persisted)
        self.assertIn('编辑结果校验失败', str(error))

    @patch('app.services.image_generation.call_image_agent')
    @patch('app.services.image_generation.validate_image_edit_urls')
    def test_invalid_edit_is_rejected_before_upstream_submission(self, validate, call_agent) -> None:
        validate.side_effect = ImageEditValidationError('Mask 必须包含 Alpha 通道')
        payload = ImageJobCreate(
            prompt='edit',
            images=['https://example.com/source.png'],
            operation='inpaint',
            mask='https://example.com/mask.png',
            model='gpt-image-2',
            size='1024x1024',
        )

        with self.assertRaises(HTTPException) as captured:
            generate_image_job(MagicMock(), SimpleNamespace(id=1, username='user', is_superuser=False), payload)

        self.assertEqual(captured.exception.status_code, 422)
        self.assertIn('Alpha', str(captured.exception.detail))
        call_agent.assert_not_called()

    @patch('app.services.image_generation.call_image_agent')
    @patch('app.services.image_generation.validate_image_edit_urls')
    def test_edit_dimensions_must_match_declared_output_before_submission(self, validate, call_agent) -> None:
        validate.return_value = ValidatedImageEdit(
            Image.new('RGBA', (800, 800), (255, 0, 0, 255)),
            Image.new('L', (800, 800), 0),
            800,
            800,
            'PNG',
            'source',
            'mask',
        )
        payload = ImageJobCreate(
            prompt='edit',
            images=['https://example.com/source.png'],
            operation='inpaint',
            mask='https://example.com/mask.png',
            model='gpt-image-2',
            size='1024x1024',
        )

        with self.assertRaises(HTTPException) as captured:
            generate_image_job(MagicMock(), SimpleNamespace(id=1, username='user', is_superuser=False), payload)

        self.assertEqual(captured.exception.status_code, 422)
        self.assertIn('必须与源图和 Mask 一致', str(captured.exception.detail))
        call_agent.assert_not_called()


if __name__ == '__main__':
    unittest.main()

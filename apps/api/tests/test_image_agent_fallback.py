from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from app.integrations.image_agent import (
    FALLBACK_MODEL,
    PRIMARY_MODEL,
    ImageAgentCompletedOutputError,
    ImageAgentTaskFailedError,
    _build_payload,
    _extract_image_urls,
    call_image_agent,
)
from app.schemas.image_workspace import ImageJobCreate


class ImageAgentFallbackTests(unittest.TestCase):
    def setUp(self) -> None:
        settings_patcher = patch('app.integrations.image_agent.get_settings')
        settings = settings_patcher.start().return_value
        settings.image_agent_api_key = 'test-only-key'
        self.addCleanup(settings_patcher.stop)

    @patch('app.integrations.image_agent._generate_with_model')
    def test_primary_success_returns_without_fallback(self, generate) -> None:
        generate.return_value = (
            ['https://example.com/primary.png'],
            PRIMARY_MODEL,
            {'status': 'completed'},
            'primary-task',
            'requested=1, actual=1',
        )

        result = json.loads(call_image_agent('test', n=1, size='1024x1024'))

        self.assertEqual(result['model'], PRIMARY_MODEL)
        self.assertEqual(generate.call_count, 1)
        self.assertEqual(generate.call_args.args[3], PRIMARY_MODEL)

    @patch('app.integrations.image_agent._generate_with_model')
    def test_completed_primary_with_unparsed_output_never_falls_back(self, generate) -> None:
        generate.side_effect = ImageAgentCompletedOutputError('completed output parse error')

        with self.assertRaises(ImageAgentCompletedOutputError):
            call_image_agent('test', n=1, size='1024x1024')

        self.assertEqual(generate.call_count, 1)
        self.assertEqual(generate.call_args.args[3], PRIMARY_MODEL)

    @patch('app.integrations.image_agent._generate_with_model')
    def test_only_explicit_failed_primary_can_use_fallback(self, generate) -> None:
        generate.side_effect = [
            ImageAgentTaskFailedError('upstream status failed'),
            (
                ['https://example.com/fallback.png'],
                FALLBACK_MODEL,
                {'status': 'completed'},
                'fallback-task',
                'requested=1, actual=1',
            ),
        ]

        result = json.loads(call_image_agent('test', n=1, size='1024x1024'))

        self.assertEqual(result['model'], FALLBACK_MODEL)
        self.assertEqual(generate.call_count, 2)

    def test_extracts_url_from_unknown_nested_output_shape(self) -> None:
        payload = {'outputs': {'artifacts': [{'asset': {'fileUrl': 'https://example.com/result.png'}}]}}
        self.assertEqual(_extract_image_urls(payload), ['https://example.com/result.png'])

    def test_extracts_url_from_root_result_shape(self) -> None:
        payload = {'status': 'completed', 'result': {'url': 'https://example.com/root-result.png'}}
        self.assertEqual(_extract_image_urls(payload), ['https://example.com/root-result.png'])

    def test_image_payload_defaults_to_one_and_caps_at_three(self) -> None:
        self.assertEqual(_build_payload('test')['input']['n'], 1)
        self.assertEqual(_build_payload('test', n=9)['input']['n'], 3)

    def test_edit_payload_uses_singular_image_and_mask_with_gpt_image_2(self) -> None:
        payload = _build_payload(
            'extend the background',
            'https://example.com/source.png',
            model=PRIMARY_MODEL,
            operation='outpaint',
            mask_url='https://example.com/mask.png',
        )
        self.assertEqual(payload['model'], PRIMARY_MODEL)
        self.assertEqual(payload['input']['image'], 'https://example.com/source.png')
        self.assertEqual(payload['input']['mask'], 'https://example.com/mask.png')
        self.assertNotIn('images', payload['input'])

    @patch('app.integrations.image_agent._generate_with_model')
    def test_edit_never_falls_back_from_gpt_image_2(self, generate) -> None:
        generate.side_effect = ImageAgentTaskFailedError('upstream status failed')

        with self.assertRaises(RuntimeError):
            call_image_agent(
                'edit',
                reference_image_url='https://example.com/source.png',
                mask_url='https://example.com/mask.png',
                operation='inpaint',
                size='1024x1024',
            )

        self.assertEqual(generate.call_count, 1)
        self.assertEqual(generate.call_args.args[3], PRIMARY_MODEL)

    def test_edit_schema_rejects_flux_and_missing_inputs(self) -> None:
        with self.assertRaisesRegex(ValueError, '仅支持 gpt-image-2'):
            ImageJobCreate(
                prompt='edit',
                operation='inpaint',
                model='FLUX2',
                images=['https://example.com/source.png'],
                mask='https://example.com/mask.png',
            )
        with self.assertRaisesRegex(ValueError, '必须提供 mask'):
            ImageJobCreate(
                prompt='edit',
                operation='outpaint',
                model='gpt-image-2',
                images=['https://example.com/source.png'],
            )


if __name__ == '__main__':
    unittest.main()

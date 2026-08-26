from __future__ import annotations

import unittest
from unittest.mock import patch

from pydantic import ValidationError

from app.integrations.minimax_h3 import extract_result_url, submit_task
from app.schemas.minimax_h3 import MiniMaxH3TaskCreate


class MiniMaxH3SchemaTests(unittest.TestCase):
    def test_text_payload_contains_ratio_without_reference_fields(self) -> None:
        payload = MiniMaxH3TaskCreate(
            mode='text_to_video',
            prompt='A product rotating on a studio table',
            ratio='16:9',
        ).to_upstream_input()
        self.assertEqual(payload['ratio'], '16:9')
        self.assertNotIn('reference_images', payload)
        self.assertNotIn('first_frame', payload)

    def test_frame_payload_omits_ratio(self) -> None:
        payload = MiniMaxH3TaskCreate(
            mode='frame_to_video',
            prompt='Move the camera slowly forward',
            first_frame='https://example.com/first.png',
        ).to_upstream_input()
        self.assertNotIn('ratio', payload)
        self.assertEqual(payload['first_frame'], 'https://example.com/first.png')

    def test_audio_cannot_be_the_only_reference(self) -> None:
        with self.assertRaises(ValidationError):
            MiniMaxH3TaskCreate(
                mode='multimodal_reference',
                prompt='Follow the rhythm',
                reference_audio=['https://example.com/music.mp3'],
            )


class MiniMaxH3IntegrationTests(unittest.TestCase):
    @patch('app.integrations.minimax_h3._request_json')
    def test_submit_always_injects_exact_model(self, request_json) -> None:
        request_json.return_value = {'id': 'task-123'}
        task_id = submit_task({'prompt': 'test', 'ratio': '16:9'})
        self.assertEqual(task_id, 'task-123')
        submitted = request_json.call_args.args[2]
        self.assertEqual(submitted['model'], 'MiniMax-H3')

    def test_extract_nested_result_url(self) -> None:
        data = {'outputs': [{'video': {'url': 'https://example.com/result.mp4'}}]}
        self.assertEqual(extract_result_url(data), 'https://example.com/result.mp4')


if __name__ == '__main__':
    unittest.main()

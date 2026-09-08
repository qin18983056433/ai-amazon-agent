from __future__ import annotations

import unittest
from urllib.error import URLError
from unittest.mock import MagicMock, patch

from app.integrations.hermes_agent import (
    _call_chat_completion,
    _extract_message_content,
    _is_connection_refused,
    _parse_json_object,
    call_hermes_agent_json,
)


class HermesJsonParsingTests(unittest.TestCase):
    def test_detects_nested_connection_refused_without_matching_other_network_errors(self) -> None:
        self.assertTrue(_is_connection_refused(URLError(ConnectionRefusedError(10061, 'refused'))))
        self.assertFalse(_is_connection_refused(URLError(TimeoutError('timed out'))))

    @patch('app.integrations.hermes_agent.time.sleep')
    @patch('app.integrations.hermes_agent.build_opener')
    def test_structured_connection_refusal_can_retry_without_general_retries(self, build, sleep) -> None:
        response = MagicMock()
        response.__enter__.return_value.read.return_value = b'{"choices": []}'
        opener = build.return_value
        opener.open.side_effect = [
            URLError(ConnectionRefusedError(10061, 'refused')),
            response,
        ]

        result = _call_chat_completion([], retries=0, refused_retries=1)

        self.assertEqual(result, {'choices': []})
        self.assertEqual(opener.open.call_count, 2)
        sleep.assert_called_once_with(1)

    def test_extracts_block_message_content(self) -> None:
        data = {'choices': [{'message': {'content': [{'type': 'text', 'text': '{"status":'}, {'type': 'text', 'text': '"ok"}'}]}}]}
        self.assertEqual(_extract_message_content(data), '{"status":"ok"}')

    def test_parses_fenced_json_after_thinking(self) -> None:
        raw = '<think>internal reasoning</think>\n```json\n{"status":"completed","artifacts":[]}\n```'
        self.assertEqual(_parse_json_object(raw)['status'], 'completed')

    def test_finds_json_inside_surrounding_text(self) -> None:
        raw = '任务完成。结果如下：\n{"status":"completed","artifacts":[]}\n请查收。'
        self.assertEqual(_parse_json_object(raw)['status'], 'completed')

    @patch('app.integrations.hermes_agent._call_chat_completion')
    def test_market_call_forces_json_response_format(self, completion) -> None:
        completion.return_value = {
            'choices': [{'message': {'content': '{"status":"ok"}'}, 'finish_reason': 'stop'}],
        }
        self.assertEqual(call_hermes_agent_json('test'), {'status': 'ok'})
        extra = completion.call_args.kwargs['extra']
        self.assertEqual(extra['response_format'], {'type': 'json_object'})
        self.assertEqual(extra['temperature'], 0)

    @patch('app.integrations.hermes_agent._call_chat_completion')
    def test_invalid_content_raises_diagnostic_error(self, completion) -> None:
        completion.return_value = {
            'choices': [{'message': {'content': 'not-json'}, 'finish_reason': 'stop'}],
        }
        with self.assertRaisesRegex(RuntimeError, '不是完整JSON'):
            call_hermes_agent_json('test')


if __name__ == '__main__':
    unittest.main()

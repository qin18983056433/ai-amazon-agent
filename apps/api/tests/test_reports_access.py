from __future__ import annotations

from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import HTTPException
import requests

from app.api.v1.endpoints.reports import download_report, list_report_people, list_reports


def upstream_response(content: bytes = b'report') -> requests.Response:
    response = requests.Response()
    response.status_code = 200
    response._content = content
    response.headers['Content-Type'] = 'text/markdown; charset=utf-8'
    return response


class ReportsAccessTests(unittest.TestCase):
    @patch('app.api.v1.endpoints.reports._upstream_get')
    def test_regular_user_download_is_forced_to_person_preview(self, upstream):
        upstream.return_value = upstream_response()
        user = SimpleNamespace(is_superuser=False, report_person_name='王玉轩')
        response = download_report(7, user, 'Bearer token')
        self.assertEqual(response.body, b'report')
        upstream.assert_called_once_with(
            '/api/v1/reports/7/preview',
            'Bearer token',
            {'person': '王玉轩'},
        )

    @patch('app.api.v1.endpoints.reports._upstream_get')
    def test_admin_download_keeps_full_report(self, upstream):
        upstream.return_value = upstream_response()
        user = SimpleNamespace(is_superuser=True, report_person_name=None)
        download_report(8, user, 'Bearer token')
        upstream.assert_called_once_with('/api/v1/reports/8/download', 'Bearer token')

    def test_regular_user_without_mapping_is_denied(self):
        user = SimpleNamespace(is_superuser=False, report_person_name=None)
        with self.assertRaises(HTTPException) as denied:
            list_report_people(user, 'Bearer token')
        self.assertEqual(denied.exception.status_code, 403)

    @patch('app.api.v1.endpoints.reports._upstream_get')
    def test_regular_user_list_does_not_expose_summary_or_file_path(self, upstream):
        upstream.return_value = upstream_response(
            b'{"items":[{"id":1,"title":"daily","report_type":"daily","summary":"private","file_path":"secret.md"}],"total":1}'
        )
        user = SimpleNamespace(is_superuser=False, report_person_name='王玉轩')
        payload = list_reports(user, 'Bearer token', 'daily', 1, 20)
        self.assertEqual(payload['items'][0]['id'], 1)
        self.assertNotIn('summary', payload['items'][0])
        self.assertNotIn('file_path', payload['items'][0])


if __name__ == '__main__':
    unittest.main()

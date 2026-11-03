"""Offline security/compatibility tests. All COS calls are mocked."""
from __future__ import annotations

import asyncio
import io
import json
import os
import unittest
from importlib.metadata import version
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace

os.environ.setdefault('TENCENT_COS_SECRET_ID', 'test-secret-id')
os.environ.setdefault('TENCENT_COS_SECRET_KEY', 'test-secret-key')
os.environ.setdefault('TENCENT_COS_BUCKET', 'image-bucket')
os.environ.setdefault('TENCENT_COS_PUBLIC_BASE_URL', 'https://image-bucket.example.com')
os.environ.setdefault('MARKET_RESEARCH_COS_BUCKET', 'private-report-bucket')
os.environ.setdefault('INTERNAL_API_TOKEN', 'test-internal-token')

import app as service
from python_multipart import MultipartParser, parse_form
from python_multipart.exceptions import MultipartParseError

BOUNDARY = b'security-test-boundary'


def multipart(content=b'PNG fixture', content_type=b'image/png', extra_headers=b'', filename=b'test.png'):
    return (b'--'+BOUNDARY+b'\r\nContent-Disposition: form-data; name="file"; filename="'+filename+b'"\r\n'
            +extra_headers+b'Content-Type: '+content_type+b'\r\n\r\n'+content+b'\r\n--'+BOUNDARY+b'--\r\n')


def invoke_upload(body):
    async def invoke():
        sent = []
        delivered = False
        async def receive():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {'type':'http.request', 'body':body, 'more_body':False}
            return {'type':'http.disconnect'}
        async def send(message):
            sent.append(message)
        scope = {'type':'http','asgi':{'version':'3.0'},'http_version':'1.1', 'method':'POST',
                 'scheme':'http','path':'/upload','raw_path':b'/upload','query_string':b'',
                 'server':('test',80),'client':('127.0.0.1',12345),'root_path':'',
                 'headers':[(b'content-type',b'multipart/form-data; boundary='+BOUNDARY),(b'content-length',str(len(body)).encode())]}
        await service.app(scope,receive,send)
        status = next(m['status'] for m in sent if m['type']=='http.response.start')
        raw = b''.join(m.get('body',b'') for m in sent if m['type']=='http.response.body')
        return status,json.loads(raw)
    return asyncio.run(invoke())


class MultipartSecurityTests(unittest.TestCase):
    def test_exact_patched_version_is_in_use(self):
        self.assertEqual(version('python-multipart'), '0.0.32')

    def test_normal_upload_preserves_response_contract_without_network(self):
        content = b'PNG fixture'
        with patch.object(service, '_upload_object_with_retry', return_value=(1,{'Content-Length':len(content)})) as upload, patch.object(service,'VERIFY_PUBLIC_URL',False):
            status,result = invoke_upload(multipart(content))
        self.assertEqual(status,200)
        self.assertTrue(result['success'])
        self.assertEqual(result['size'],len(content))
        self.assertTrue(result['key'].startswith('input-images/'))
        self.assertEqual(result['images'],[result['image_url']])
        self.assertEqual(upload.call_args.args[0],content)

    def test_large_part_header_is_rejected_before_storage(self):
        body = multipart(extra_headers=b'X-Long: '+b'a'*5000+b'\r\n')
        with self.assertRaises(MultipartParseError):
            MultipartParser(BOUNDARY).write(body)
        with patch.object(service,'_upload_object_with_retry') as upload:
            status,result = invoke_upload(body)
        self.assertEqual(status,400)
        self.assertEqual(result['detail'],'There was an error parsing the body')
        upload.assert_not_called()

    def test_many_part_headers_are_rejected_before_storage(self):
        body = multipart(extra_headers=b'X-Repeat: a\r\n'*12)
        with self.assertRaises(MultipartParseError):
            MultipartParser(BOUNDARY).write(body)
        with patch.object(service,'_upload_object_with_retry') as upload:
            status,_ = invoke_upload(body)
        self.assertEqual(status,400)
        upload.assert_not_called()

    def test_negative_content_length_fails_without_reading_body(self):
        class Unreadable:
            def read(self, *args):
                raise AssertionError('must reject negative length before reading')
        with self.assertRaisesRegex(ValueError,'non-negative'):
            parse_form({'Content-Type':b'application/x-www-form-urlencoded','Content-Length':b'-1'},Unreadable(),None,None)

    def test_semicolon_cannot_smuggle_a_second_form_field(self):
        content=b'key=value;admin=true&safe=yes'
        fields=[]
        parse_form({'Content-Type':b'application/x-www-form-urlencoded','Content-Length':str(len(content)).encode()},io.BytesIO(content),fields.append,None)
        values={field.field_name:field.value for field in fields}
        self.assertEqual(values,{b'key':b'value;admin=true',b'safe':b'yes'})

    def test_existing_size_content_type_and_empty_checks_still_apply(self):
        cases=[(multipart(b''),400), (multipart(content_type=b'application/octet-stream'),400)]
        for body,expected in cases:
            with self.subTest(expected=expected), patch.object(service,'_upload_object_with_retry') as upload:
                self.assertEqual(invoke_upload(body)[0],expected)
                upload.assert_not_called()
        with patch.object(service,'MAX_FILE_SIZE_MB',0), patch.object(service,'_upload_object_with_retry') as upload:
            self.assertEqual(invoke_upload(multipart(b'xx'))[0],413)
            upload.assert_not_called()

    def test_filename_is_not_used_as_a_storage_path(self):
        with patch.object(service,'_upload_object_with_retry',return_value=(1,{})), patch.object(service,'VERIFY_PUBLIC_URL',False):
            status,result = invoke_upload(multipart(filename=b'../../outside.png'))
        self.assertEqual(status,200)
        self.assertNotIn('..',result['key'])
        self.assertNotIn('outside',result['key'])

    def test_upload_read_is_bounded_before_size_rejection(self):
        file = SimpleNamespace(filename='test.png',content_type='image/png',read=AsyncMock(return_value=b'xx'))
        with patch.object(service,'MAX_FILE_SIZE_MB',0), self.assertRaises(service.HTTPException) as error:
            asyncio.run(service.upload_image(file, None))
        self.assertEqual(error.exception.status_code,413)
        file.read.assert_awaited_once_with(1)


if __name__ == '__main__':
    unittest.main()

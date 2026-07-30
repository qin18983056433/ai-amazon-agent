from __future__ import annotations

import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

import requests

from app.core.config import get_settings


def upload_image_bytes(filename: str, content: bytes, content_type: str = 'application/octet-stream') -> str:
    settings = get_settings()
    url = f"{settings.image_upload_base_url.rstrip('/')}/upload"
    boundary = '----LepingBoundary7MA4YWxkTrZu0gW'

    body = []
    body.append(f'--{boundary}\r\n'.encode('utf-8'))
    body.append(
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'.encode('utf-8')
    )
    body.append(f'Content-Type: {content_type}\r\n\r\n'.encode('utf-8'))
    body.append(content)
    body.append(f'\r\n--{boundary}--\r\n'.encode('utf-8'))
    payload = b''.join(body)

    request = Request(
        url,
        data=payload,
        headers={
            'Content-Type': f'multipart/form-data; boundary={boundary}',
        },
        method='POST',
    )
    try:
        with urlopen(request, timeout=settings.image_upload_timeout_seconds) as response:
            data = json.loads(response.read().decode('utf-8'))
    except HTTPError as exc:
        detail = exc.read().decode('utf-8', errors='ignore')
        raise RuntimeError(f'Image upload HTTP {exc.code}: {detail}') from exc
    except URLError as exc:
        raise RuntimeError(f'Image upload connection failed: {exc.reason}') from exc

    for key in ('url', 'public_url', 'image_url', 'data'):
        value = data.get(key) if isinstance(data, dict) else None
        if isinstance(value, str) and value.startswith('http'):
            return value
        if isinstance(value, dict):
            for nested_key in ('url', 'public_url', 'image_url'):
                nested_value = value.get(nested_key)
                if isinstance(nested_value, str) and nested_value.startswith('http'):
                    return nested_value

    raise RuntimeError('Image upload response did not contain a public url')


def upload_image_from_url(source_url: str, filename: str) -> str:
    settings = get_settings()
    parsed = urlparse(source_url)
    referer = f'{parsed.scheme}://{parsed.netloc}/' if parsed.scheme and parsed.netloc else source_url
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36',
        'Accept': 'image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8',
        'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
        'Referer': referer,
        'Connection': 'close',
        'Cache-Control': 'no-cache',
        'Pragma': 'no-cache',
    }

    try:
        response = requests.get(source_url, headers=headers, timeout=settings.image_upload_timeout_seconds)
        response.raise_for_status()
        content = response.content
        content_type = response.headers.get('Content-Type', 'image/png')
    except requests.HTTPError as exc:
        status_code = exc.response.status_code if exc.response is not None else 'unknown'
        detail = ''
        if exc.response is not None:
            detail = exc.response.text[:200].strip()
        if status_code == 403:
            raise RuntimeError(
                f'源图片地址拒绝访问（HTTP 403）。可能是防盗链、反爬策略或临时链接限制。source_host={parsed.netloc}; detail={detail or "forbidden"}'
            ) from exc
        raise RuntimeError(f'Image download HTTP {status_code}: {detail or exc}') from exc
    except requests.RequestException as exc:
        raise RuntimeError(f'Image download connection failed: {exc}') from exc

    if not content:
        raise RuntimeError('Image download succeeded but response body was empty')

    return upload_image_bytes(filename, content, content_type)

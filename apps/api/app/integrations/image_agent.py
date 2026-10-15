from __future__ import annotations

import json
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit, urlunsplit
from urllib.request import Request, urlopen

from app.core.config import get_settings
from app.services.image_size import inspect_image_size

PRIMARY_MODEL = 'gpt-image-2'
FALLBACK_MODEL = 'gpt-image-2-dev'
FLUX2_API_URL = 'http://192.168.10.14:7866/predict'
FLUX2_CANCEL_URL = 'http://192.168.10.14:7866/cancel'
FLUX2_FILE_BASE_URL = 'http://192.168.10.14:7866'


class ImageAgentTransientRequestError(RuntimeError):
    """A temporary upstream transport/server error that is safe to retry for GET requests."""


class ImageAgentSubmissionError(RuntimeError):
    """The submit response is unknown, so automatically submitting again could duplicate a task."""


class ImageAgentPollingError(RuntimeError):
    """The task was submitted, but its final status could not be confirmed."""


class ImageAgentCompletedOutputError(RuntimeError):
    """The upstream task completed, so submitting a fallback would duplicate a paid generation."""


class ImageAgentTaskFailedError(RuntimeError):
    """The upstream explicitly marked the task failed; a fallback model may be attempted."""


def _request_json(url: str, payload: dict | None, api_key: str, timeout_seconds: int, method: str = 'POST') -> dict:
    body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode('utf-8')
    request = Request(
        url,
        data=body,
        headers={
            'Authorization': f'Bearer {api_key}',
            'Content-Type': 'application/json',
        },
        method=method,
    )
    try:
        with urlopen(request, timeout=timeout_seconds) as response:
            raw_body = response.read().decode('utf-8', errors='ignore')
            try:
                return json.loads(raw_body)
            except json.JSONDecodeError:
                return {'raw': raw_body}
    except HTTPError as exc:
        detail = exc.read().decode('utf-8', errors='ignore')
        if exc.code in {408, 425, 429, 500, 502, 503, 504}:
            raise ImageAgentTransientRequestError(f'Image agent {method} {url} HTTP {exc.code}: {detail}') from exc
        raise RuntimeError(f'Image agent {method} {url} HTTP {exc.code}: {detail}') from exc
    except URLError as exc:
        raise ImageAgentTransientRequestError(f'Image agent {method} {url} connection failed: {exc.reason}') from exc
    except (TimeoutError, ConnectionResetError) as exc:
        raise ImageAgentTransientRequestError(f'Image agent {method} {url} connection failed: {exc}') from exc


def _extract_task_id(data: dict) -> str:
    return str(data.get('id', '') or data.get('task_id', '') or '').strip()


def _extract_status(data: dict) -> str:
    return str(data.get('status', '') or '').strip().lower()


def _extract_image_urls(data: dict) -> list[str]:
    outputs = data.get('outputs') or data.get('data') or data

    def collect_urls(value: object) -> list[str]:
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return []
            if text.startswith('http://') or text.startswith('https://'):
                return [text]
            return []
        if isinstance(value, list):
            urls: list[str] = []
            for item in value:
                urls.extend(collect_urls(item))
            return urls
        if isinstance(value, dict):
            urls: list[str] = []
            for key in (
                'url', 'image_url', 'image', 'src', 'href', 'download_url',
                'file_url', 'fileUrl', 'uri', 'images', 'image_urls',
                'output', 'outputs', 'result', 'results', 'data',
            ):
                if key in value:
                    urls.extend(collect_urls(value.get(key)))
            if not urls:
                for nested_value in value.values():
                    urls.extend(collect_urls(nested_value))
            return urls
        return []

    unique_urls: list[str] = []
    for url in collect_urls(outputs):
        if url not in unique_urls:
            unique_urls.append(url)
    return unique_urls


def _build_payload(
    prompt: str,
    reference_image_url: str | None = None,
    style_hint: str | None = None,
    model: str = PRIMARY_MODEL,
    n: int = 1,
    quality: str = 'auto',
    size: str = 'auto',
    operation: str = 'generate',
    mask_url: str | None = None,
) -> dict:
    final_prompt = prompt
    if style_hint:
        final_prompt = f'{prompt}\n\n风格偏好：{style_hint}'
    input_payload = {
        'prompt': final_prompt,
        'quality': quality,
        'size': size,
        'n': int(max(1, min(3, n))),
    }
    if operation in {'outpaint', 'inpaint'}:
        if model != PRIMARY_MODEL:
            raise ValueError('Image edits must use gpt-image-2')
        if not reference_image_url or not mask_url:
            raise ValueError('Image edits require both image and mask')
        # The upstream image agent exposes the official Images edit contract as
        # image + mask strings. Generation/reference requests keep the existing
        # images[] contract so this change does not alter ordinary generation.
        input_payload['image'] = reference_image_url
        input_payload['mask'] = mask_url
    elif reference_image_url:
        input_payload['images'] = [reference_image_url]

    return {
        'model': model,
        'input': input_payload,
    }


def _submit_task(payload: dict, base_url: str, api_key: str, timeout_seconds: int) -> str:
    submit_url = f"{base_url.rstrip('/')}/task/submit"
    try:
        data = _request_json(submit_url, payload, api_key, timeout_seconds, 'POST')
    except ImageAgentTransientRequestError as exc:
        raise ImageAgentSubmissionError(f'Image task submit connection interrupted; submission status is unknown: {exc}') from exc
    task_id = _extract_task_id(data)
    if not task_id:
        raise RuntimeError(f'Image submit response missing task id: {json.dumps(data, ensure_ascii=False)}')
    return task_id


def _poll_task(
    task_id: str,
    base_url: str,
    api_key: str,
    timeout_seconds: int,
    max_attempts: int = 180,
    sleep_seconds: int = 5,
    total_wait_timeout_seconds: int = 900,
) -> tuple[str, list[str], dict]:
    last_data: dict = {}
    started_at = time.monotonic()
    consecutive_transient_errors = 0
    max_consecutive_transient_errors = 5
    for attempt in range(1, max_attempts + 1):
        if time.monotonic() - started_at >= total_wait_timeout_seconds:
            return 'timeout', [], last_data
        try:
            data = _request_json(f"{base_url.rstrip('/')}/task/{task_id}", None, api_key, timeout_seconds, 'GET')
            consecutive_transient_errors = 0
        except ImageAgentTransientRequestError as exc:
            consecutive_transient_errors += 1
            last_data = {
                'status': 'poll_retry',
                'task_id': task_id,
                'attempt': attempt,
                'consecutive_errors': consecutive_transient_errors,
                'error': str(exc),
            }
            if consecutive_transient_errors >= max_consecutive_transient_errors:
                raise ImageAgentPollingError(
                    f'Image task {task_id} status query connection failed after '
                    f'{consecutive_transient_errors} retries: {exc}'
                ) from exc
            remaining_seconds = total_wait_timeout_seconds - (time.monotonic() - started_at)
            if remaining_seconds <= 0:
                return 'timeout', [], last_data
            time.sleep(min(sleep_seconds, max(0, remaining_seconds)))
            continue
        last_data = data
        status = _extract_status(data)
        if status == 'completed':
            image_urls = _extract_image_urls(data)
            return status, image_urls, data
        if status == 'failed':
            return status, [], data
        if attempt < max_attempts:
            remaining_seconds = total_wait_timeout_seconds - (time.monotonic() - started_at)
            if remaining_seconds <= 0:
                return 'timeout', [], last_data
            time.sleep(min(sleep_seconds, max(0, remaining_seconds)))
    return 'timeout', [], last_data


def _generate_with_model(
    prompt: str,
    reference_image_url: str | None,
    style_hint: str | None,
    model: str,
    n: int = 1,
    quality: str = 'auto',
    size: str = 'auto',
    operation: str = 'generate',
    mask_url: str | None = None,
) -> tuple[list[str], str, dict, str, str]:
    settings = get_settings()
    base_url = settings.image_agent_base_url.rstrip('/')
    payload = _build_payload(
        prompt,
        reference_image_url,
        style_hint,
        model=model,
        n=n,
        quality=quality,
        size=size,
        operation=operation,
        mask_url=mask_url,
    )
    task_id = _submit_task(payload, base_url, settings.image_agent_api_key, settings.image_agent_timeout_seconds)
    status, image_urls, raw = _poll_task(
        task_id,
        base_url,
        settings.image_agent_api_key,
        settings.image_agent_poll_timeout_seconds,
        max_attempts=settings.image_agent_poll_max_attempts,
        sleep_seconds=settings.image_agent_poll_interval_seconds,
        total_wait_timeout_seconds=settings.image_agent_total_wait_timeout_seconds,
    )
    if status != 'completed':
        if status == 'timeout':
            raise ImageAgentPollingError(
                f'Image task {task_id} status query timed out; task may still be running upstream'
            )
        raise ImageAgentTaskFailedError(
            f'Image task not completed: {status} {json.dumps(raw, ensure_ascii=False)}'
        )
    if not image_urls:
        raise ImageAgentCompletedOutputError(
            f'Image task {task_id} completed but its output URL could not be parsed; '
            'fallback was not submitted to avoid duplicate billing: '
            f'{json.dumps(raw, ensure_ascii=False)}'
        )
    actual_count = len(image_urls)
    return image_urls, model, raw, task_id, f'requested={n}, actual={actual_count}'


def _normalize_flux2_size(size: str) -> tuple[int, int, str]:
    normalized_size = size if size and size != 'auto' else '1024x1024'
    if normalized_size == '2048x2048':
        normalized_size = '1024x1024'
    try:
        width_text, height_text = normalized_size.lower().split('x', 1)
        width = int(width_text)
        height = int(height_text)
    except (ValueError, AttributeError):
        width = 1024
        height = 1024
        normalized_size = '1024x1024'
    return width, height, normalized_size


def _build_flux2_url(path: str) -> str:
    cleaned = path.strip()
    if cleaned.startswith('http://') or cleaned.startswith('https://'):
        parsed = urlsplit(cleaned)
        if 'file=' in parsed.path:
            prefix, suffix = parsed.path.split('file=', 1)
            safe_path = f'{prefix}file={quote(suffix, safe="/:._-")}'
            return urlunsplit((parsed.scheme, parsed.netloc, safe_path, parsed.query, parsed.fragment))
        return cleaned
    if cleaned.startswith('/file='):
        return f'{FLUX2_FILE_BASE_URL}{cleaned[:6]}{quote(cleaned[6:], safe="/:._-")}'
    if cleaned.startswith('/file/'):
        return f'{FLUX2_FILE_BASE_URL}{cleaned}'
    if cleaned.startswith('file='):
        return f'{FLUX2_FILE_BASE_URL}/{cleaned[:5]}{quote(cleaned[5:], safe="/:._-")}'
    return f'{FLUX2_FILE_BASE_URL}/file={quote(cleaned, safe="/:._-")}'


def _extract_flux2_urls(data: object) -> list[str]:
    urls: list[str] = []

    def collect(value: object) -> None:
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return
            if text.startswith('http://') or text.startswith('https://') or text.startswith('/file') or text.startswith('file=') or text.endswith(('.png', '.jpg', '.jpeg', '.webp')):
                urls.append(_build_flux2_url(text))
            return
        if isinstance(value, list):
            for item in value:
                collect(item)
            return
        if isinstance(value, dict):
            for key in ('url', 'image_url', 'image', 'path', 'name', 'images', 'image_urls', 'output', 'outputs', 'data', 'result', 'results'):
                if key in value:
                    collect(value.get(key))

    collect(data)
    unique_urls: list[str] = []
    for url in urls:
        if url not in unique_urls:
            unique_urls.append(url)
    return unique_urls


def cancel_flux2_agent(job_id: str) -> dict:
    request = Request(
        FLUX2_CANCEL_URL,
        data=json.dumps({'job_id': job_id}).encode('utf-8'),
        headers={
            'Content-Type': 'application/json',
        },
        method='POST',
    )
    try:
        with urlopen(request, timeout=10) as response:
            raw_body = response.read().decode('utf-8', errors='ignore')
            raw = json.loads(raw_body)
            status_text = str(raw.get('status') or '').strip().lower()
            if status_text in {'cancelled', 'no_match'}:
                return {'status': status_text}
            return {'status': status_text or 'cancelled'}
    except HTTPError as exc:
        detail = exc.read().decode('utf-8', errors='ignore')
        raise RuntimeError(f'FLUX2 cancel HTTP {exc.code}: {detail}') from exc
    except URLError as exc:
        raise RuntimeError(f'FLUX2 cancel connection failed: {exc.reason}') from exc
    except json.JSONDecodeError as exc:
        raise RuntimeError(f'FLUX2 cancel returned invalid JSON: {exc}') from exc


def call_flux2_agent(
    prompt: str,
    n: int = 1,
    size: str = '1024x1024',
    image_url: str | None = None,
    job_id: str | None = None,
) -> str:
    settings = get_settings()
    normalized_n = int(max(1, min(4, n)))
    width, height, _normalized_size = _normalize_flux2_size(size)
    
    # Download and encode reference image if provided
    image_data = None
    if image_url:
        try:
            img_resp = urlopen(image_url, timeout=30)
            import base64
            image_data = 'data:image/png;base64,' + base64.b64encode(img_resp.read()).decode()
        except Exception as exc:
            print(f'[flux2] failed to download reference image: {exc}', file=sys.stderr)
    
    payload = {
        "data": [prompt, image_data, width, height, 28, 3.5, -1, normalized_n]
    }
    if job_id:
        payload['job_id'] = job_id

    request = Request(
        FLUX2_API_URL,
        data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
        headers={
            'Content-Type': 'application/json',
        },
        method='POST',
    )

    try:
        with urlopen(request, timeout=settings.flux2_timeout_seconds) as response:
            raw_body = response.read().decode('utf-8', errors='ignore')
            raw = json.loads(raw_body)
    except HTTPError as exc:
        detail = exc.read().decode('utf-8', errors='ignore')
        raise RuntimeError(f'FLUX2 HTTP {exc.code}: {detail}') from exc
    except URLError as exc:
        raise RuntimeError(f'FLUX2 connection failed: {exc.reason}') from exc
    except json.JSONDecodeError as exc:
        raise RuntimeError(f'FLUX2 returned invalid JSON: {exc}') from exc

    if str(raw.get('status') or '').strip().lower() == 'cancelled':
        return json.dumps({'success': False, 'cancelled': True, 'model': 'FLUX2', 'image_urls': [], 'flux_job_id': job_id}, ensure_ascii=False)

    image_urls = _extract_flux2_urls(raw)
    if not image_urls:
        raise RuntimeError(f'FLUX2 returned no images: {json.dumps(raw, ensure_ascii=False)}')

    return json.dumps(
        {
            'success': True,
            'model': 'FLUX2',
            'image_urls': image_urls,
            'answer': '\n'.join([f'![生成图片 {index + 1}]({url})' for index, url in enumerate(image_urls)]),
            'raw': raw,
            'count_info': f'requested={normalized_n}, actual={len(image_urls)}',
            'submitted_payload': payload,
            'flux_job_id': job_id,
        },
        ensure_ascii=False,
    )


def call_image_agent(
    prompt: str,
    reference_image_url: str | None = None,
    style_hint: str | None = None,
    n: int = 1,
    quality: str = 'auto',
    size: str = 'auto',
    operation: str = 'generate',
    mask_url: str | None = None,
) -> str:
    settings = get_settings()
    if not settings.image_agent_api_key:
        raise RuntimeError('Image agent API key is empty')

    normalized_n = int(max(1, min(3, n)))
    size_info = inspect_image_size(size)
    normalized_size = size_info.normalized
    if operation not in {'generate', 'outpaint', 'inpaint'}:
        raise ValueError(f'Unsupported image operation: {operation}')
    if operation != 'generate' and not size_info.gpt_image_2_compatible:
        raise ValueError(f'gpt-image-2 不支持该尺寸：{size_info.incompatibility_reason}')
    last_error: RuntimeError | None = None
    primary_task_id = ''
    fallback_task_id = ''
    primary_attempted = False

    if operation == 'generate':
        models = (PRIMARY_MODEL, FALLBACK_MODEL) if size_info.gpt_image_2_compatible else (FALLBACK_MODEL,)
    else:
        models = (PRIMARY_MODEL,)
    for model in models:
        try:
            if model == PRIMARY_MODEL:
                primary_attempted = True
            image_urls, used_model, raw, task_id, count_info = _generate_with_model(
                prompt,
                reference_image_url,
                style_hint,
                model,
                n=normalized_n,
                quality=quality,
                size=normalized_size,
                operation=operation,
                mask_url=mask_url,
            )
            if used_model == PRIMARY_MODEL:
                primary_task_id = task_id
            else:
                fallback_task_id = task_id
            print('[image-agent] submitted_payload=', json.dumps(_build_payload(
                prompt,
                reference_image_url,
                style_hint,
                model=used_model,
                n=normalized_n,
                quality=quality,
                size=normalized_size,
                operation=operation,
                mask_url=mask_url,
            ), ensure_ascii=False))
            print('[image-agent] raw_response=', json.dumps(raw, ensure_ascii=False))
            print('[image-agent] extracted_image_count=', len(image_urls))
            return json.dumps(
                {
                    'success': True,
                    'model': used_model,
                    'image_urls': image_urls,
                    'answer': '\n'.join([f'![生成图片 {index + 1}]({url})' for index, url in enumerate(image_urls)]),
                    'raw': raw,
                    'task_id_primary': primary_task_id,
                    'task_id_fallback': fallback_task_id,
                    'primary_attempted': primary_attempted,
                    'size_routing_reason': size_info.incompatibility_reason,
                    'count_info': count_info,
                    'submitted_payload': _build_payload(
                        prompt,
                        reference_image_url,
                        style_hint,
                        model=used_model,
                        n=normalized_n,
                        quality=quality,
                        size=normalized_size,
                        operation=operation,
                        mask_url=mask_url,
                    ),
                },
                ensure_ascii=False,
            )
        except (ImageAgentSubmissionError, ImageAgentPollingError, ImageAgentCompletedOutputError):
            raise
        except ImageAgentTaskFailedError as exc:
            last_error = exc
            continue
        except RuntimeError:
            # Transport, parsing and local runtime errors do not prove that the paid
            # upstream task failed. Never submit a second model in an ambiguous state.
            raise

    raise RuntimeError(str(last_error) if last_error else 'Image agent request failed')

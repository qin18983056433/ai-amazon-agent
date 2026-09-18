from __future__ import annotations

import copy
import json
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from app.core.config import get_settings

_MODULE_PATH = Path(__file__).resolve()
BASE_DIR = next(
    (parent for parent in _MODULE_PATH.parents if (parent / 'workflows').is_dir()),
    Path.cwd(),
)
WORKFLOW_DIR = BASE_DIR / 'workflows'
WORKFLOW_DIR_FALLBACK = BASE_DIR.parent / 'workflows'

WORKFLOW_FILES = {
    'start_end_frame_video': [WORKFLOW_DIR / '首尾帧视频生成.json', WORKFLOW_DIR_FALLBACK / '首尾帧视频生成.json'],
    'image_audio_video': [WORKFLOW_DIR / '图片语音合成视频生成.json', WORKFLOW_DIR_FALLBACK / '图片语音合成视频生成.json'],
    'image_to_video': [WORKFLOW_DIR / '图生视频.json', WORKFLOW_DIR_FALLBACK / '图生视频.json'],
    'text_to_video': [WORKFLOW_DIR / '文生视频.json', WORKFLOW_DIR_FALLBACK / '文生视频.json'],
}


class ComfyUIError(RuntimeError):
    pass


def load_workflow_template(workflow_type: str) -> dict:
    paths = WORKFLOW_FILES.get(workflow_type)
    if not paths:
        raise ComfyUIError(f'Workflow template not found for {workflow_type}')
    for path in paths:
        if path.exists():
            return json.loads(path.read_text(encoding='utf-8'))
    raise ComfyUIError(f'Workflow template not found for {workflow_type}')


def _update_node(workflow: dict, node_id: str, **inputs) -> None:
    node = workflow.get(node_id)
    if not isinstance(node, dict):
        return
    node_inputs = node.setdefault('inputs', {})
    node_inputs.update(inputs)


def _prepare_image_input(image_url: str) -> dict | str:
    if not image_url:
        return ''
    if image_url.startswith('http://') or image_url.startswith('https://'):
        return upload_image_to_comfyui(image_url)
    return image_url


def _safe_filename(filename: str, default: str = 'reference.png') -> str:
    clean = filename.strip().replace('\\', '/').split('/')[-1].strip()
    if not clean:
        return default
    for ch in '<>:"|?*':
        clean = clean.replace(ch, '_')
    return clean


def _download_bytes(source_url: str) -> tuple[bytes, str, str]:
    settings = get_settings()
    request = Request(source_url, method='GET')
    try:
        with urlopen(request, timeout=settings.comfyui_timeout_seconds) as response:
            content = response.read()
            content_type = response.headers.get_content_type() or 'application/octet-stream'
            filename = _safe_filename(source_url.rsplit('/', 1)[-1] or 'reference.png')
            return content, filename, content_type
    except HTTPError as exc:
        detail = exc.read().decode('utf-8', errors='ignore')
        raise ComfyUIError(f'Failed to download image {exc.code}: {detail}') from exc
    except URLError as exc:
        raise ComfyUIError(f'Failed to download image: {exc.reason}') from exc


def _update_if_present(workflow: dict, candidates: list[tuple[str, dict]]) -> bool:
    updated = False
    for node_id, inputs in candidates:
        node = workflow.get(node_id)
        if isinstance(node, dict):
            node_inputs = node.setdefault('inputs', {})
            node_inputs.update(inputs)
            updated = True
    return updated


def build_workflow(workflow_type: str, params: dict) -> dict:
    workflow = copy.deepcopy(load_workflow_template(workflow_type))
    prompt = params.get('prompt') or params.get('positive_prompt') or params.get('text_prompt') or ''
    negative_prompt = params.get('negative_prompt') or params.get('negative') or ''
    frame_rate = params.get('frame_rate') or params.get('fps')
    duration = params.get('duration') or params.get('seconds')
    width = params.get('width')
    height = params.get('height')
    reference_image_url = params.get('reference_image_url') or params.get('image_url') or params.get('reference_url') or ''
    start_frame_url = params.get('start_frame_url') or params.get('first_frame_url') or ''
    end_frame_url = params.get('end_frame_url') or params.get('last_frame_url') or ''
    audio_url = params.get('audio_url') or params.get('voice_url') or ''

    if workflow_type == 'text_to_video':
        _update_node(workflow, '267:266', value=prompt)
        if negative_prompt:
            _update_node(workflow, '267:247', text=negative_prompt)
        if frame_rate is not None:
            _update_node(workflow, '267:260', value=int(frame_rate))
        if duration is not None:
            _update_node(workflow, '267:225', value=int(float(duration)))
        if width is not None:
            _update_node(workflow, '267:257', value=int(width))
        if height is not None:
            _update_node(workflow, '267:258', value=int(height))
    elif workflow_type == 'image_to_video':
        _update_node(workflow, '320:319', value=prompt)
        _update_node(workflow, '320:313', text=negative_prompt or '')
        if frame_rate is not None:
            _update_node(workflow, '320:300', value=int(frame_rate))
        if duration is not None:
            _update_node(workflow, '320:301', value=int(float(duration)))
        if width is not None:
            _update_node(workflow, '320:312', value=int(width))
        if height is not None:
            _update_node(workflow, '320:299', value=int(height))
        if reference_image_url:
            prepared_image = _prepare_image_input(reference_image_url)
            if isinstance(prepared_image, dict):
                debug_value = prepared_image.get('name') or prepared_image.get('filename') or prepared_image
            else:
                debug_value = prepared_image
            print(f"[ComfyUI debug] workflow_type={workflow_type} 269.image={debug_value}")
            _update_node(workflow, '269', image=prepared_image.get('name') if isinstance(prepared_image, dict) else prepared_image)
        _update_node(workflow, '320:302', value=False)
    elif workflow_type == 'start_end_frame_video':
        _update_node(workflow, '129:128', text=prompt)
        if negative_prompt:
            _update_node(workflow, '129:112', text=negative_prompt)
        if frame_rate is not None:
            _update_node(workflow, '129:114', value=int(frame_rate))
        if duration is not None:
            _update_node(workflow, '129:102', value=int(float(duration)))
        if width is not None:
            _update_node(workflow, '129:113', value=int(width))
        if height is not None:
            _update_node(workflow, '129:98', value=int(height))
        if start_frame_url:
            _update_node(workflow, '31', image=_prepare_image_input(start_frame_url))
        if end_frame_url:
            _update_node(workflow, '39', image=_prepare_image_input(end_frame_url))
    elif workflow_type == 'image_audio_video':
        _update_node(workflow, '340:319', value=prompt)
        if negative_prompt:
            _update_node(workflow, '340:314', text=negative_prompt)
        if frame_rate is not None:
            _update_node(workflow, '340:323', value=int(frame_rate))
        if duration is not None:
            _update_node(workflow, '340:331', value=float(duration))
        if width is not None:
            _update_node(workflow, '340:330', value=int(width))
        if height is not None:
            _update_node(workflow, '340:324', value=int(height))
        if reference_image_url:
            prepared_image = _prepare_image_input(reference_image_url)
            print(f"[ComfyUI debug] workflow_type={workflow_type} 269.image={prepared_image}")
            _update_node(workflow, '269', image=prepared_image)
        if audio_url:
            _update_node(workflow, '276', audio=audio_url, audioUI=audio_url)
    return workflow


def submit_workflow(workflow: dict) -> dict:
    settings = get_settings()
    url = f"{settings.comfyui_base_url.rstrip('/')}/prompt"
    payload = json.dumps({'prompt': workflow, 'client_id': 'ai-amazon-agent'}, ensure_ascii=False).encode('utf-8')
    request = Request(url, data=payload, headers={'Content-Type': 'application/json'}, method='POST')
    try:
        with urlopen(request, timeout=settings.comfyui_timeout_seconds) as response:
            return json.loads(response.read().decode('utf-8'))
    except HTTPError as exc:
        detail = exc.read().decode('utf-8', errors='ignore')
        raise ComfyUIError(f'ComfyUI HTTP {exc.code}: {detail}') from exc
    except URLError as exc:
        raise ComfyUIError(f'ComfyUI connection failed: {exc.reason}') from exc


def upload_image_to_comfyui(source_url: str) -> dict:
    if not source_url:
        return {}
    settings = get_settings()
    content, filename, content_type = _download_bytes(source_url)
    boundary = '----LepingComfyBoundary7MA4YWxkTrZu0gW'
    body = []
    body.append(f'--{boundary}\r\n'.encode('utf-8'))
    body.append(f'Content-Disposition: form-data; name="image"; filename="{_safe_filename(filename)}"\r\n'.encode('utf-8'))
    body.append(f'Content-Type: {content_type}\r\n\r\n'.encode('utf-8'))
    body.append(content)
    body.append(f'\r\n--{boundary}--\r\n'.encode('utf-8'))
    request = Request(
        f"{settings.comfyui_base_url.rstrip('/')}/upload/image",
        data=b''.join(body),
        headers={'Content-Type': f'multipart/form-data; boundary={boundary}'},
        method='POST',
    )
    try:
        with urlopen(request, timeout=settings.comfyui_timeout_seconds) as response:
            data = json.loads(response.read().decode('utf-8'))
    except HTTPError as exc:
        detail = exc.read().decode('utf-8', errors='ignore')
        raise ComfyUIError(f'ComfyUI upload HTTP {exc.code}: {detail}') from exc
    except URLError as exc:
        raise ComfyUIError(f'ComfyUI upload connection failed: {exc.reason}') from exc

    if not isinstance(data, dict):
        raise ComfyUIError('ComfyUI upload did not return a usable image name')

    if 'name' in data or 'filename' in data:
        return data
    nested = data.get('data')
    if isinstance(nested, dict):
        return nested
    raise ComfyUIError('ComfyUI upload did not return a usable image name')


def fetch_history(prompt_id: str) -> dict:
    settings = get_settings()
    url = f"{settings.comfyui_base_url.rstrip('/')}/history/{prompt_id}"
    request = Request(url, method='GET')
    try:
        with urlopen(request, timeout=settings.comfyui_timeout_seconds) as response:
            return json.loads(response.read().decode('utf-8'))
    except HTTPError as exc:
        detail = exc.read().decode('utf-8', errors='ignore')
        raise ComfyUIError(f'ComfyUI history HTTP {exc.code}: {detail}') from exc
    except URLError as exc:
        raise ComfyUIError(f'ComfyUI history connection failed: {exc.reason}') from exc

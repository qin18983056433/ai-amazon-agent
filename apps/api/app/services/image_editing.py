from __future__ import annotations

import hashlib
from dataclasses import dataclass
from io import BytesIO
from urllib.parse import urlparse

import requests
from PIL import Image, ImageFilter, UnidentifiedImageError


MAX_EDIT_IMAGE_BYTES = 50 * 1024 * 1024
MAX_EDIT_EDGE = 3840
MAX_EDIT_PIXELS = 8_294_400
SUPPORTED_EDIT_FORMATS = {'PNG', 'JPEG', 'WEBP'}
MAX_COMPOSITE_FEATHER_RADIUS = 16
OUTPUT_MEDIA_TYPES = {
    'PNG': ('png', 'image/png'),
    'JPEG': ('jpg', 'image/jpeg'),
    'WEBP': ('webp', 'image/webp'),
}


class ImageEditValidationError(ValueError):
    """The source image or mask violates the GPT Image edit contract."""


class ImageEditOutputError(RuntimeError):
    """The generated output cannot be safely composited with the protected source."""


@dataclass(frozen=True)
class ValidatedImageEdit:
    source_rgba: Image.Image
    mask_alpha: Image.Image
    width: int
    height: int
    source_format: str
    source_sha256: str
    mask_sha256: str


def _download_limited(url: str, timeout_seconds: int, *, label: str) -> bytes:
    parsed = urlparse(url)
    if parsed.scheme not in {'http', 'https'} or not parsed.netloc:
        raise ImageEditValidationError(f'{label}必须是可访问的 HTTP(S) 地址')
    try:
        with requests.get(url, stream=True, timeout=timeout_seconds) as response:
            response.raise_for_status()
            declared_size = int(response.headers.get('Content-Length') or 0)
            if declared_size > MAX_EDIT_IMAGE_BYTES:
                raise ImageEditValidationError(f'{label}不能超过 50MB')
            chunks: list[bytes] = []
            total = 0
            for chunk in response.iter_content(chunk_size=1024 * 1024):
                if not chunk:
                    continue
                total += len(chunk)
                if total > MAX_EDIT_IMAGE_BYTES:
                    raise ImageEditValidationError(f'{label}不能超过 50MB')
                chunks.append(chunk)
    except ImageEditValidationError:
        raise
    except requests.RequestException as exc:
        raise ImageEditValidationError(f'{label}下载失败：{exc}') from exc
    payload = b''.join(chunks)
    if not payload:
        raise ImageEditValidationError(f'{label}内容为空')
    return payload


def _open_image(payload: bytes, *, label: str) -> tuple[Image.Image, str]:
    try:
        with Image.open(BytesIO(payload)) as image:
            image_format = str(image.format or '').upper()
            if image_format not in SUPPORTED_EDIT_FORMATS:
                raise ImageEditValidationError(f'{label}仅支持 PNG、JPEG 或 WEBP')
            if image.width > MAX_EDIT_EDGE or image.height > MAX_EDIT_EDGE or image.width * image.height > MAX_EDIT_PIXELS:
                raise ImageEditValidationError(
                    f'{label}超出处理范围：最大边长 {MAX_EDIT_EDGE}px、总像素不超过 {MAX_EDIT_PIXELS:,}'
                )
            image.load()
            return image.copy(), image_format
    except ImageEditValidationError:
        raise
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ImageEditValidationError(f'{label}不是有效图片') from exc


def validate_image_edit_urls(source_url: str, mask_url: str, timeout_seconds: int) -> ValidatedImageEdit:
    source_bytes = _download_limited(source_url, timeout_seconds, label='源图')
    mask_bytes = _download_limited(mask_url, timeout_seconds, label='Mask')
    source, source_format = _open_image(source_bytes, label='源图')
    mask, mask_format = _open_image(mask_bytes, label='Mask')

    if source_format != mask_format:
        raise ImageEditValidationError('源图与 Mask 必须使用相同图片格式')
    if source.size != mask.size:
        raise ImageEditValidationError(
            f'源图与 Mask 尺寸必须一致；源图为 {source.width}x{source.height}，Mask 为 {mask.width}x{mask.height}'
        )
    if 'A' not in mask.getbands():
        raise ImageEditValidationError('Mask 必须包含 Alpha 通道')

    mask_alpha = mask.getchannel('A').copy()
    alpha_extrema = mask_alpha.getextrema()
    if not isinstance(alpha_extrema, tuple) or alpha_extrema[0] == alpha_extrema[1]:
        raise ImageEditValidationError('Mask 必须同时包含可编辑透明区域与受保护区域')

    return ValidatedImageEdit(
        source_rgba=source.convert('RGBA'),
        mask_alpha=mask_alpha,
        width=source.width,
        height=source.height,
        source_format=source_format,
        source_sha256=hashlib.sha256(source_bytes).hexdigest(),
        mask_sha256=hashlib.sha256(mask_bytes).hexdigest(),
    )


def validate_generated_output_bytes(
    generated_bytes: bytes,
    edit: ValidatedImageEdit,
) -> tuple[str, str]:
    """Validate an upstream edit without changing its encoded bytes.

    Outpaint results are intentionally persisted byte-for-byte after this
    check. Re-compositing them with the input canvas can splice together two
    different global compositions and create a visible displaced strip.
    """
    image_format = _validate_generated_output(generated_bytes, edit)
    return OUTPUT_MEDIA_TYPES[image_format]


def composite_generated_output(
    generated_bytes: bytes,
    edit: ValidatedImageEdit,
) -> bytes:
    """Keep an inpaint edit inside its mask while softly blending its edge."""
    _validate_generated_output(generated_bytes, edit)
    try:
        with Image.open(BytesIO(generated_bytes)) as generated:
            generated.load()
            generated_rgba = generated.convert('RGBA')
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ImageEditOutputError('模型输出不是有效图片') from exc

    min_edge = min(edit.width, edit.height)
    feather_radius = 0 if min_edge < 64 else min(
        MAX_COMPOSITE_FEATHER_RADIUS,
        max(2, round(min_edge * 0.01)),
    )
    composite_mask = edit.mask_alpha
    if feather_radius:
        composite_mask = composite_mask.filter(ImageFilter.MinFilter(feather_radius * 2 + 1))
        composite_mask = composite_mask.filter(ImageFilter.GaussianBlur(feather_radius / 2))
    composited = Image.composite(edit.source_rgba, generated_rgba, composite_mask)
    output = BytesIO()
    composited.save(output, format='PNG')
    return output.getvalue()


def _validate_generated_output(generated_bytes: bytes, edit: ValidatedImageEdit) -> str:
    try:
        with Image.open(BytesIO(generated_bytes)) as generated:
            generated.load()
            image_format = str(generated.format or '').upper()
            if image_format not in OUTPUT_MEDIA_TYPES:
                raise ImageEditOutputError('模型输出仅支持 PNG、JPEG 或 WEBP')
            if generated.size != (edit.width, edit.height):
                raise ImageEditOutputError(
                    f'模型输出尺寸 {generated.width}x{generated.height} 与编辑画布 {edit.width}x{edit.height} 不一致'
                )
            return image_format
    except ImageEditOutputError:
        raise
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ImageEditOutputError('模型输出不是有效图片') from exc


def download_generated_output(url: str, timeout_seconds: int) -> bytes:
    try:
        return _download_limited(url, timeout_seconds, label='模型输出')
    except ImageEditValidationError as exc:
        raise ImageEditOutputError(str(exc)) from exc

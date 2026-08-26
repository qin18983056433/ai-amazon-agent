from __future__ import annotations

import re
from dataclasses import dataclass


GPT_IMAGE_2_MAX_EDGE = 3840
GPT_IMAGE_2_MIN_PIXELS = 655_360
GPT_IMAGE_2_MAX_PIXELS = 8_294_400
GPT_IMAGE_2_MAX_ASPECT_RATIO = 3

_SIZE_PATTERN = re.compile(r'^\s*(\d+)\s*[xX×*]\s*(\d+)\s*$')


@dataclass(frozen=True)
class ImageSizeInfo:
    normalized: str
    width: int | None
    height: int | None
    gpt_image_2_compatible: bool
    incompatibility_reason: str | None = None


def inspect_image_size(value: str | None) -> ImageSizeInfo:
    text = (value or 'auto').strip()
    if not text or text.lower() == 'auto':
        return ImageSizeInfo('auto', None, None, True)

    match = _SIZE_PATTERN.fullmatch(text)
    if match is None:
        raise ValueError('尺寸格式错误，请输入“宽x高”，例如 1600x1600')

    width = int(match.group(1))
    height = int(match.group(2))
    if width <= 0 or height <= 0:
        raise ValueError('图片宽度和高度必须大于 0')

    normalized = f'{width}x{height}'
    total_pixels = width * height
    if width > GPT_IMAGE_2_MAX_EDGE or height > GPT_IMAGE_2_MAX_EDGE:
        raise ValueError(f'图片最大边长不能超过 {GPT_IMAGE_2_MAX_EDGE}px')
    if total_pixels > GPT_IMAGE_2_MAX_PIXELS:
        raise ValueError(f'图片总像素不能超过 {GPT_IMAGE_2_MAX_PIXELS:,}')

    if width % 16 != 0 or height % 16 != 0:
        return ImageSizeInfo(normalized, width, height, False, '宽度和高度必须都是 16 的倍数')
    if total_pixels < GPT_IMAGE_2_MIN_PIXELS:
        return ImageSizeInfo(normalized, width, height, False, f'总像素不能低于 {GPT_IMAGE_2_MIN_PIXELS:,}')
    if max(width, height) / min(width, height) > GPT_IMAGE_2_MAX_ASPECT_RATIO:
        return ImageSizeInfo(normalized, width, height, False, '长短边比例不能超过 3:1')

    return ImageSizeInfo(normalized, width, height, True)


def normalize_image_size(value: str | None) -> str:
    return inspect_image_size(value).normalized


def is_gpt_image_2_size_compatible(value: str | None) -> bool:
    return inspect_image_size(value).gpt_image_2_compatible

from __future__ import annotations

from typing import Any, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, Field, field_validator, model_validator


MiniMaxH3Mode = Literal['text_to_video', 'frame_to_video', 'multimodal_reference']
MiniMaxH3Resolution = Literal['768P', '2K']
MiniMaxH3Ratio = Literal['21:9', '16:9', '4:3', '1:1', '3:4', '9:16', 'adaptive']


def _validate_public_url(value: str) -> str:
    normalized = value.strip()
    parsed = urlparse(normalized)
    if parsed.scheme not in {'http', 'https'} or not parsed.netloc:
        raise ValueError('素材地址必须是有效的 HTTP 或 HTTPS URL')
    return normalized


class MiniMaxH3TaskCreate(BaseModel):
    mode: MiniMaxH3Mode
    prompt: str = Field(min_length=1, max_length=7000)
    resolution: MiniMaxH3Resolution = '2K'
    duration: int = Field(default=5, ge=4, le=15)
    ratio: MiniMaxH3Ratio | None = None
    aigc_watermark: bool = False
    first_frame: str | None = None
    last_frame: str | None = None
    reference_images: list[str] = Field(default_factory=list, max_length=9)
    reference_videos: list[str] = Field(default_factory=list, max_length=3)
    reference_audio: list[str] = Field(default_factory=list, max_length=3)

    @field_validator('prompt')
    @classmethod
    def validate_prompt(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError('提示词不能为空')
        return normalized

    @field_validator('first_frame', 'last_frame')
    @classmethod
    def validate_optional_url(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        return _validate_public_url(value)

    @field_validator('reference_images', 'reference_videos', 'reference_audio')
    @classmethod
    def validate_url_list(cls, values: list[str]) -> list[str]:
        normalized = [_validate_public_url(value) for value in values if value.strip()]
        if len(normalized) != len(set(normalized)):
            raise ValueError('参考素材地址不能重复')
        return normalized

    @model_validator(mode='after')
    def validate_mode_fields(self) -> 'MiniMaxH3TaskCreate':
        if self.mode == 'text_to_video':
            if self.ratio not in {'21:9', '16:9', '4:3', '1:1', '3:4', '9:16'}:
                raise ValueError('文生视频必须选择固定画面比例')
            if self.first_frame or self.last_frame or self.reference_images or self.reference_videos or self.reference_audio:
                raise ValueError('文生视频不能携带参考素材')
        elif self.mode == 'frame_to_video':
            if not self.first_frame:
                raise ValueError('首尾帧模式必须提供首帧')
            if self.ratio is not None:
                raise ValueError('首尾帧模式不能发送 ratio 参数')
            if self.reference_images or self.reference_videos or self.reference_audio:
                raise ValueError('首尾帧模式不能携带多模态参考素材')
        else:
            if self.first_frame or self.last_frame:
                raise ValueError('多模态参考模式不能携带首尾帧')
            if self.ratio is None:
                self.ratio = 'adaptive'
            if not (self.reference_images or self.reference_videos):
                if self.reference_audio:
                    raise ValueError('音频不能作为唯一参考素材')
                raise ValueError('多模态模式至少需要一张参考图片或一个参考视频')
        return self

    def to_upstream_input(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            'prompt': self.prompt,
            'resolution': self.resolution,
            'duration': self.duration,
            'aigc_watermark': self.aigc_watermark,
        }
        if self.mode == 'text_to_video':
            data['ratio'] = self.ratio
        elif self.mode == 'frame_to_video':
            data['first_frame'] = self.first_frame
            if self.last_frame:
                data['last_frame'] = self.last_frame
        else:
            data['ratio'] = self.ratio
            if self.reference_images:
                data['reference_images'] = self.reference_images
            if self.reference_videos:
                data['reference_videos'] = self.reference_videos
            if self.reference_audio:
                data['reference_audio'] = self.reference_audio
        return data


class MiniMaxH3TaskSubmitResponse(BaseModel):
    task_id: str
    status: str = 'submitted'


class MiniMaxH3TaskStatusResponse(BaseModel):
    task_id: str
    status: str
    outputs: Any | None = None
    result_url: str | None = None
    error: Any | None = None


class MiniMaxH3UploadResponse(BaseModel):
    url: str
    name: str
    media_type: Literal['image', 'video', 'audio']

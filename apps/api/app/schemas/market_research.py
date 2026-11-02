from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


SUPPORTED_MARKETS = {'US', 'JP', 'UK', 'DE', 'FR', 'IT', 'ES', 'CA'}


def _clean_market(value: str) -> str:
    market = value.strip().upper()
    if market not in SUPPORTED_MARKETS:
        raise ValueError(f'不支持的站点：{value}')
    return market


class MarketResearchInputFile(BaseModel):
    file_id: str = Field(..., min_length=1, max_length=64)
    role: Literal['market_dataset', 'keyword_dataset', 'competitor_dataset', 'product_definition', 'reviewed_cleaned', 'reviewed_data_summary']


class MarketResearchUploadResponse(BaseModel):
    file_id: str
    original_name: str
    content_type: str
    size_bytes: int
    sha256: str
    role: Literal['market_dataset', 'keyword_dataset', 'competitor_dataset', 'product_definition', 'reviewed_cleaned', 'reviewed_data_summary']
    inspection: dict[str, Any] = Field(default_factory=dict)


class OperationsResearchCreate(BaseModel):
    product_name: str = Field(..., min_length=1, max_length=255)
    marketplaces: list[str] = Field(..., min_length=1, max_length=8)
    period_end: str = Field(default='latest', max_length=16)
    keywords: dict[str, list[str]] = Field(default_factory=dict)
    category_ids: dict[str, str] = Field(default_factory=dict)
    competitor_asins: dict[str, list[str]] = Field(default_factory=dict)
    attribute_dimensions: list[str] = Field(default_factory=list, max_length=12)
    exclusion_rules: list[str] = Field(default_factory=list, max_length=20)
    max_asins_per_market: int = Field(default=300, ge=50, le=500)
    trend_months: int = Field(default=24, ge=6, le=36)
    report_language: Literal['zh-CN'] = 'zh-CN'
    output_formats: list[Literal['xlsx', 'md']] = Field(default_factory=lambda: ['xlsx', 'md'])
    input_mode: Literal['mcp_only', 'upload_only', 'hybrid'] | None = None
    input_files: list[MarketResearchInputFile] = Field(default_factory=list, max_length=5)
    cleaning_keywords: list[str] = Field(default_factory=list, max_length=20)
    user_message: str = Field(default='', max_length=4000)

    @field_validator('product_name')
    @classmethod
    def clean_product_name(cls, value: str) -> str:
        return value.strip()

    @field_validator('marketplaces')
    @classmethod
    def clean_markets(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(_clean_market(item) for item in value))

    @field_validator('cleaning_keywords')
    @classmethod
    def clean_cleaning_keywords(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(item.strip() for item in value if item.strip()))

    @model_validator(mode='after')
    def require_cleaning_keywords_for_upload(self) -> 'OperationsResearchCreate':
        if self.input_files and not self.cleaning_keywords:
            raise ValueError('上传文件时必须填写数据清洗关键词')
        return self


class OperationsResearchContinue(BaseModel):
    message: str = Field(..., min_length=1, max_length=1000)
    input_files: list[MarketResearchInputFile] = Field(default_factory=list, max_length=5)

    @field_validator('message')
    @classmethod
    def clean_message(cls, value: str) -> str:
        return value.strip()


class ProductSelectionResearchCreate(BaseModel):
    product_name: str = Field(..., min_length=1, max_length=255)
    keyword_type: Literal['exact', 'broad'] = 'broad'
    marketplace: str = Field(default='US')
    asin: str | None = Field(default=None, max_length=10)
    category: str | None = Field(default=None, max_length=255)
    keyword: str | None = Field(default=None, max_length=255)
    competitor_asins: list[str] = Field(default_factory=list, max_length=30)
    new_product_days: int = Field(default=180, ge=30, le=730)
    report_language: Literal['zh-CN'] = 'zh-CN'
    output_formats: list[Literal['xlsx', 'report_zip']] = Field(default_factory=lambda: ['xlsx', 'report_zip'])
    input_mode: Literal['mcp_only', 'upload_only', 'hybrid'] | None = None
    input_files: list[MarketResearchInputFile] = Field(default_factory=list, max_length=5)
    user_message: str = Field(default='', max_length=4000)

    @field_validator('product_name')
    @classmethod
    def clean_product_name(cls, value: str) -> str:
        return value.strip()

    @field_validator('marketplace')
    @classmethod
    def clean_market(cls, value: str) -> str:
        return _clean_market(value)

    @field_validator('asin')
    @classmethod
    def clean_asin(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        normalized = value.strip().upper()
        if len(normalized) != 10 or not normalized.isalnum():
            raise ValueError('ASIN 必须是 10 位字母或数字')
        return normalized

    @model_validator(mode='after')
    def require_research_target(self) -> 'ProductSelectionResearchCreate':
        if not self.input_files and not any((self.asin, self.category and self.category.strip(), self.keyword and self.keyword.strip())):
            raise ValueError('ASIN、类目、关键词或上传文件至少提供一项')
        return self


class ProductSelectionResearchContinue(BaseModel):
    message: str = Field(default='', max_length=1000)
    cleaning_keywords: list[str] = Field(default_factory=list, max_length=20)
    input_files: list[MarketResearchInputFile] = Field(default_factory=list, max_length=1)
    segmentation_rule_title: str | None = Field(default=None, max_length=255)
    custom_segmentation_rules: str | None = Field(default=None, max_length=8000)

    @field_validator('message')
    @classmethod
    def clean_message(cls, value: str) -> str:
        return value.strip()

    @field_validator('cleaning_keywords')
    @classmethod
    def clean_cleaning_keywords(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(item.strip() for item in value if item.strip()))

    @field_validator('segmentation_rule_title', 'custom_segmentation_rules')
    @classmethod
    def clean_optional_text(cls, value: str | None) -> str | None:
        normalized = value.strip() if value else ''
        return normalized or None


class MarketResearchJobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    research_type: Literal['operations', 'product_selection']
    product_name: str
    status: str
    stage: str
    progress_percent: int
    request: dict[str, Any]
    result: dict[str, Any] | None = None
    error_message: str | None = None
    error_code: str | None = None
    retryable: bool | None = None
    execution: dict[str, Any] = Field(default_factory=dict)
    skill_name: str | None = None
    skill_version: str | None = None
    skill_sha256: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    downloads: dict[str, str] = Field(default_factory=dict)


class MarketResearchJobListResponse(BaseModel):
    items: list[MarketResearchJobResponse]
    total: int

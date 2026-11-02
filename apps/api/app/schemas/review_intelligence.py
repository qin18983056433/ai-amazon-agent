from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class ReviewJobOptions(BaseModel):
    source_mode: Literal['xlsx', 'mcp', 'mixed'] = 'xlsx'
    marketplace: str = 'US'
    product_asin: str
    competitor_asins: list[str] = Field(default_factory=list, max_length=1000)
    file_asins: list[str] = Field(default_factory=list)
    # 市场调研接入相关（P0-1）
    market_job_id: str | None = None
    market_segment: str | None = None
    market_analysis_mode: Literal['manual', 'market', 'mixed'] = 'manual'
    manual_asins: list[str] = Field(default_factory=list, max_length=500)
    analysis_mode: Literal['FULL', 'FAST'] = 'FULL'
    # Legacy V4 values remain parseable so historical jobs can still be opened.
    # New jobs and retries expose only local_qwen and deepseek_v4_1_flash.
    model_choice: Literal['local_qwen', 'deepseek_v4_1_flash', 'deepseek_v4_flash', 'deepseek_v4_pro', 'gpt_5_6_sol', 'gpt_6_1_sol'] = 'local_qwen'
    time_window: Literal['30d', '3m', '6m', '12m', '18m', '24m', '36m', 'custom', 'all'] = '12m'
    start_date: str | None = None
    end_date: str | None = None
    include_missing_dates: bool = True
    max_reviews_per_asin: Literal[50, 100, 300, 500, 1000] = 500
    # Kept for old job payloads. New jobs use the unified automatic variant flow.
    # 固定展开子 ASIN，保证运营可以按型号、尺寸、颜色和包装数量筛选。
    # 新任务统一展开父/子 ASIN；旧值 input_asin 不再作为业务模式接受。
    variant_mode: Literal['separate_children'] = 'separate_children'
    fetch_product_detail: bool = True
    auto_competitors: int = Field(default=0, ge=0, le=10)
    fetch_keyword_overview: bool = True
    fetch_keyword_detail: bool = False
    fetch_sales_trend: bool = True
    sales_trend_months: Literal[6, 12, 14] = 12
    keyword_enrichment_limit: int = Field(default=20, ge=1, le=40)
    max_batch_tokens: int = Field(default=12000, ge=1000, le=100000)
    max_reviews_per_batch: int = Field(default=50, ge=1, le=50, description='DeepSeek V4.1 Flash默认50；其他模型由后端自动下调')
    concurrency: int = Field(default=2, ge=1, le=4, description='作为动态调度的并发上限')
    dynamic_scheduling: bool = True
    timeout_seconds: int = Field(default=300, ge=10, le=1800)
    max_attempts: int = Field(default=2, ge=1, le=5)
    mcp_requests_per_minute: int = Field(default=40, ge=1, le=80)
    cache_mode: Literal['prefer', 'refresh'] = 'prefer'
    cache_ttl_hours: int = Field(default=720, ge=1, le=720)
    checkpoint_pages: int = Field(default=5, ge=1, le=20)
    execution_owner: Literal['local_skill_worker', 'hermes'] = 'local_skill_worker'
    hermes_rescue: bool = False

    @field_validator('product_asin')
    @classmethod
    def validate_product_asin(cls, value: str) -> str:
        token = (value or '').strip().upper()
        if not token:
            return ''
        if len(token) != 10 or not token.isalnum():
            raise ValueError('产品ASIN必须是10位字母数字')
        return token

    @staticmethod
    def _normalize_asin_values(values: list[str]) -> list[str]:
        normalized: list[str] = []
        for value in values:
            for token in re.split(r'[\s,，;；、]+', value):
                asin = token.strip().upper()
                if not asin:
                    continue
                if len(asin) != 10 or not asin.isalnum():
                    raise ValueError(f'ASIN必须是10位字母数字：{asin}')
                if asin not in normalized:
                    normalized.append(asin)
        return normalized

    @field_validator('competitor_asins')
    @classmethod
    def normalize_competitor_asins(cls, values: list[str]) -> list[str]:
        normalized = cls._normalize_asin_values(values)
        if len(normalized) > 1000:
            raise ValueError('竞品ASIN最多1000个')
        return normalized

    @field_validator('file_asins')
    @classmethod
    def normalize_file_asins(cls, values: list[str]) -> list[str]:
        return cls._normalize_asin_values(values)


class VariantOverridePreviewRequest(BaseModel):
    text: str = Field(min_length=3, max_length=12000)
    model_choice: str = 'local_qwen'


class VariantOverrideConfirmRequest(BaseModel):
    asin: str
    attributes: dict[str, str] = Field(default_factory=dict, max_length=30)
    source_text: str = Field(default='', max_length=12000)

    @field_validator('asin')
    @classmethod
    def validate_asin(cls, value: str) -> str:
        token = value.strip().upper()
        if len(token) != 10 or not token.isalnum():
            raise ValueError('子ASIN必须是10位字母数字')
        return token


class ReviewJobStatus(BaseModel):
    job_id: str
    status: str
    stage: str
    progress: int
    processed: int = 0
    total: int = 0
    metrics: dict = Field(default_factory=dict)
    executor: str | None = None
    execution_id: str | None = None
    message: str = ''
    error: str | None = None
    summary: dict | None = None
    downloads: dict[str, str] = Field(default_factory=dict)


class ReviewRetryRequest(BaseModel):
    model_choice: Literal['local_qwen', 'deepseek_v4_1_flash', 'deepseek_v4_flash', 'deepseek_v4_pro', 'gpt_5_6_sol', 'gpt_6_1_sol'] | None = None
    execution_owner: Literal['local_skill_worker', 'hermes'] | None = None
    hermes_rescue: bool | None = None


class ReviewExecutionStartedRequest(BaseModel):
    executor: Literal['hermes']
    execution_id: str = Field(min_length=1, max_length=120)
    worker_pid: int = Field(gt=0)
    dispatch_generation: str = Field(min_length=1, max_length=120)


class ReviewChatRequest(BaseModel):
    # 普通追问可能包含较长的运营背景或粘贴片段；完整 Rufus/Alex 材料仍走
    # 独立的 200000 字导入接口，避免无限制内容直接进入模型上下文。
    question: str = Field(min_length=1, max_length=20000)
    reasoning: bool = False
    # 悬浮球聊天可选模型：默认本地；本地被分析任务占满时可切云端，避免排队超时。
    model_choice: Literal['local_qwen', 'deepseek_v4_1_flash'] = 'local_qwen'


class ReviewChatResponse(BaseModel):
    answer: str


class AlexQaTextImportRequest(BaseModel):
    text: str = Field(min_length=1, max_length=200000)
    source: str = Field(default='人工粘贴', max_length=50)


class AlexQaSummary(BaseModel):
    total: int = 0
    sources: dict[str, int] = Field(default_factory=dict)
    added: int = 0
    preview: list[dict] = Field(default_factory=list)
    top_questions: list[dict] = Field(default_factory=list)
    last_updated: str | None = None
    exports: list[dict] = Field(default_factory=list)


class AlexQaAnalysisResponse(BaseModel):
    total: int = 0
    classified: int = 0
    insight_count: int = 0
    scope: dict = Field(default_factory=dict)
    export_id: str = ''
    downloads: dict[str, str] = Field(default_factory=dict)


class AlexQaAnalyzeRequest(BaseModel):
    scope_mode: Literal['product', 'product_and_competitors'] = 'product'
    filter_query: str = Field(default='', max_length=500)
    model_choice: Literal['local_qwen', 'deepseek_v4_1_flash'] = 'local_qwen'


class AlexQaScopePreviewResponse(BaseModel):
    filter_query: str = ''
    criteria: list[str] = Field(default_factory=list)
    matched_asins: list[str] = Field(default_factory=list)
    matched_variants: int = 0
    total_variants: int = 0
    excluded_variants: int = 0
    matched_reviews: int = 0
    low_sample_warning: bool = False


class AlexQaAutoRequest(BaseModel):
    questions: list[str] = Field(default_factory=list, max_length=20)
    keyword: str = Field(default='', max_length=100)
    scope_mode: Literal['product', 'product_and_competitors'] = 'product'
    filter_query: str = Field(default='', max_length=500)
    confirmed: bool = False
    model_choice: Literal['local_qwen', 'deepseek_v4_1_flash'] = 'local_qwen'

    @field_validator('questions')
    @classmethod
    def validate_questions(cls, values: list[str]) -> list[str]:
        output: list[str] = []
        for value in values:
            question = value.strip()
            if not question:
                continue
            if len(question) > 500:
                raise ValueError('每个 Rufus/Alex 问题最多500字符')
            if question not in output:
                output.append(question)
        return output


class AlexQaAutoStatus(BaseModel):
    status: str = 'idle'
    message: str = ''
    total: int = 0
    completed: int = 0
    failed: int = 0
    pending: int = 0
    current_question: str = ''
    can_resume: bool = False
    questions: list[dict] = Field(default_factory=list)
    download: str = ''

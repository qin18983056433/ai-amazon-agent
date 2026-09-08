from typing import Literal

from pydantic import BaseModel, Field


ModuleKey = Literal[
    'home',
    'workspace',
    'daily_report',
    'listing',
    'review_insights',
    'text_to_image',
    'video_generation',
    'ad_optimizer',
    'market_research',
    'financial_analysis',
    'agent',
    'admin',
    'other',
    'market_competitor',
    'review_demand',
    'offsite_product',
    'listing_draft',
    'keyword_promotion',
    'visual',
    'listing_final',
    'advertising',
    'reports',
    'logistics_automation',
]


class PageViewCreate(BaseModel):
    module_key: ModuleKey
    page_path: str = Field(..., min_length=1, max_length=512)


class FeedbackCreate(BaseModel):
    category: Literal['problem', 'suggestion', 'complaint', 'other']
    module_key: ModuleKey
    page_path: str = Field(..., min_length=1, max_length=512)
    message: str = Field(..., min_length=2, max_length=4000)
    user_agent: str | None = Field(default=None, max_length=512)
    viewport: str | None = Field(default=None, max_length=32)


class FeedbackStatusUpdate(BaseModel):
    status: Literal['new', 'reviewing', 'resolved', 'closed']


class FeedbackItem(BaseModel):
    id: int
    username: str
    category: str
    module_key: str
    page_path: str
    message: str
    user_agent: str | None = None
    viewport: str | None = None
    status: str
    created_at: str
    updated_at: str


class ModuleUsageItem(BaseModel):
    user_id: int
    username: str
    module_key: str
    page_view_count: int
    api_request_count: int
    api_success_count: int
    api_failure_count: int
    last_used_at: str


class UsageSummaryResponse(BaseModel):
    days: int
    total_page_views: int
    total_api_requests: int
    active_users: int
    items: list[ModuleUsageItem]

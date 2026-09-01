from pydantic import BaseModel, Field


class ListingKeywordPreview(BaseModel):
    keywords: list[str]
    total_rows: int
    unique_count: int


class ListingGenerateRequest(BaseModel):
    product_name: str = Field(..., min_length=1, description='产品名称')
    asin: str | None = Field(default=None, description='ASIN')
    market: str = Field(default='US', description='目标站点')
    brand: str | None = Field(default=None, description='品牌名')
    category: str | None = Field(default=None, description='产品类目')
    material: str | None = Field(default=None, description='材质')
    dimensions: str | None = Field(default=None, description='尺寸')
    features: list[str] = Field(default_factory=list, description='卖点列表')
    scenes: list[str] = Field(default_factory=list, description='使用场景列表')
    keywords: list[str] = Field(..., min_length=1, description='关键词列表')
    selling_points: list[str] = Field(default_factory=list, description='核心卖点')
    tone: str = Field(default='professional', description='文案语气')
    review_analysis: dict | None = None
    rufus_analysis: dict | None = None
    keyword_analysis: dict | None = None
    market_analysis: dict | None = None


class ListingResult(BaseModel):
    schema_version: str | None = None
    title: str
    bullet_points: list[str]
    description: str
    search_terms: str
    used_keywords: list[str]
    aplus_content: dict | None = None
    product_selling_points: list[dict] = Field(default_factory=list)
    image_prompts: dict | None = None
    aplus_video: dict | None = None
    decision_rationale: list[dict] = Field(default_factory=list)
    evidence_index: list[dict] = Field(default_factory=list)


class ListingGenerateResponse(BaseModel):
    task_id: str
    status: str
    result: ListingResult

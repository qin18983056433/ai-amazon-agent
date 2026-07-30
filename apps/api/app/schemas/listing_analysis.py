from __future__ import annotations

from pydantic import BaseModel, Field


class ReviewAnalysisRequest(BaseModel):
    asin: str = Field(..., min_length=1)
    competitor_asins: list[str] = Field(default_factory=list)
    reviews: list[dict] | None = None


class ReviewAnalysisResponse(BaseModel):
    summary: dict
    positive_top5: list[dict]
    negative_top5: list[dict]
    user_personas: list[dict]
    usage_scenes: list[dict]
    scene_image_suggestions: list[dict]
    battle_card: dict


class RufusAnalysisRequest(BaseModel):
    product_info: dict = Field(default_factory=dict)
    review_analysis: dict | None = None
    manual_rufus_questions: list[str] = Field(default_factory=list)


class RufusAnalysisResponse(BaseModel):
    rufus_qa_simulation: list[dict]
    feature_ranking: list[dict]
    consumer_questions: list[dict]
    overlooked_scenes: list[dict]
    sentiment_summary: dict
    competitive_advantage_1: dict
    competitive_advantage_2: dict

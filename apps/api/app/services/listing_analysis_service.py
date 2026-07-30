from __future__ import annotations

import json
from typing import Any

from app.integrations.hermes_agent import call_hermes_agent_json


def _wrap_skill_prompt(skill_name: str, payload: dict[str, Any]) -> str:
    return (
        f'你执行 {skill_name} skill。\n\n'
        '输入数据：\n'
        f'{json.dumps(payload, ensure_ascii=False, indent=2)}\n\n'
        '只输出JSON，不要其他文字。'
    )


def analyze_review_skill(
    asin: str,
    competitor_asins: list[str],
    reviews: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if reviews:
        from app.services.review_service import analyze_reviews

        return analyze_reviews(reviews)

    payload = {
        'asin': asin,
        'competitor_asins': competitor_asins,
    }
    prompt = _wrap_skill_prompt('review-analysis', payload)
    return call_hermes_agent_json(prompt)


def analyze_rufus_skill(
    product_info: dict[str, Any],
    review_analysis: dict[str, Any] | None,
    manual_rufus_questions: list[str] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        'product_name': product_info.get('product_name', ''),
        'asin': product_info.get('asin', ''),
        'brand': product_info.get('brand', ''),
        'category': product_info.get('category', ''),
        'market': product_info.get('market', ''),
        'product_params': {
            'material': product_info.get('material', ''),
            'dimensions': product_info.get('dimensions', ''),
            'features': product_info.get('features', []),
            'scenes': product_info.get('scenes', []),
        },
        'manual_rufus_questions': manual_rufus_questions or [],
    }
    if review_analysis:
        payload['reviews_summary'] = {
            'top_positive': [item.get('point') or item.get('word', '') for item in (review_analysis.get('positive_top5') or [])],
            'top_negative': [item.get('point') or item.get('word', '') for item in (review_analysis.get('negative_top5') or [])],
            'common_scenes': [item.get('scene', '') for item in (review_analysis.get('usage_scenes') or [])],
        }
    prompt = (
        '你执行 rufus-analysis skill。\n\n'
        '输入数据：\n'
        f'{json.dumps(payload, ensure_ascii=False, indent=2)}\n\n'
        '输出要求：\n'
        '- 必须输出严格 JSON 对象，顶层必须包含 rufus_qa_simulation、feature_ranking、consumer_questions、overlooked_scenes、sentiment_summary、competitive_advantage_1、competitive_advantage_2。\n'
        '- 不要输出数组作为顶层 JSON。\n'
        '- 每条 QA 必须包含 question、question_cn（中文翻译）、answer、answer_cn（中文翻译）、insight_type、source。\n'
        '- feature_ranking 每条必须包含 rank、feature_en、feature_cn、reason_en、reason_cn。\n'
        '- AI 模拟 10-15 组问答。\n'
        '- 用户自定义问题（manual_rufus_questions）的 source 标记为 manual_input，其余标记为 ai_simulated。\n'
    )
    parsed = call_hermes_agent_json(prompt)
    if isinstance(parsed, list):
        parsed = {
            'rufus_qa_simulation': parsed,
            'feature_ranking': [],
            'consumer_questions': [],
            'overlooked_scenes': [],
            'sentiment_summary': {},
            'competitive_advantage_1': {},
            'competitive_advantage_2': {},
        }
    if not isinstance(parsed, dict):
        raise RuntimeError('Hermes JSON response must be an object')
    parsed.setdefault('rufus_qa_simulation', [])
    parsed.setdefault('feature_ranking', [])
    parsed.setdefault('consumer_questions', [])
    parsed.setdefault('overlooked_scenes', [])
    parsed.setdefault('sentiment_summary', {})
    parsed.setdefault('competitive_advantage_1', {})
    parsed.setdefault('competitive_advantage_2', {})
    return parsed

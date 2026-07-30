from __future__ import annotations

import json
from typing import Any

from app.integrations.hermes_agent import call_hermes_agent_json
from app.services.hermes_validation import require_keys


def _normalize_list(parsed: dict[str, Any], *paths: tuple[str, ...]) -> list[dict[str, Any]]:
    current: Any = parsed
    for path in paths:
        current = parsed
        for key in path:
            if not isinstance(current, dict):
                current = None
                break
            current = current.get(key)
        if isinstance(current, list):
            return current
    return []


def _normalize_scene_image_suggestions(parsed: dict[str, Any]) -> list[dict[str, Any]]:
    return _normalize_list(parsed, ('scene_image_suggestions',), ('scene_image_ranking',), ('scenes_and_audience', 'scene_image_suggestions'))


def analyze_reviews(reviews: list[dict]) -> dict[str, Any]:
    prompt = (
        '你执行 review-analysis skill。\n\n'
        '输入数据：\n'
        f'{json.dumps(reviews, ensure_ascii=False, indent=2)}\n\n'
        '只输出JSON，不要其他文字。'
    )
    parsed = call_hermes_agent_json(prompt)
    result: dict[str, Any] = {
        'summary': parsed.get('summary', {}),
        'positive_top5': parsed.get('positive_top5') or _normalize_list(parsed, ('positive_insights', 'top_positive_words')),
        'negative_top5': parsed.get('negative_top5') or _normalize_list(parsed, ('negative_insights', 'top_negative_words')),
        'user_personas': parsed.get('user_personas') or _normalize_list(parsed, ('scenes_and_audience', 'user_profiles')),
        'usage_scenes': parsed.get('usage_scenes') or _normalize_list(parsed, ('positive_insights', 'common_scenarios')) or _normalize_list(parsed, ('scenes_and_audience', 'usage_scenarios')),
        'scene_image_suggestions': _normalize_scene_image_suggestions(parsed),
        'battle_card': parsed.get('battle_card', {}),
    }
    return require_keys(result, ['summary', 'positive_top5', 'negative_top5', 'user_personas', 'usage_scenes', 'scene_image_suggestions', 'battle_card'], 'review-analysis')

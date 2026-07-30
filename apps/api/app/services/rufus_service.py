from __future__ import annotations

import json
import re
from typing import Any

from app.integrations.hermes_agent import call_hermes_agent_json
from app.services.hermes_validation import require_keys


def analyze_rufus(payload: dict) -> dict[str, Any]:
    prompt = (
        '你执行 rufus-analysis skill。\n\n'
        '输入数据：\n'
        f'{json.dumps(payload, ensure_ascii=False, indent=2)}\n\n'
        '只输出JSON，不要其他文字。'
    )
    parsed = call_hermes_agent_json(prompt)
    return require_keys(
        parsed,
        [
            'rufus_qa_simulation',
            'feature_ranking',
            'consumer_questions',
            'overlooked_scenes',
            'sentiment_summary',
            'competitive_advantage_1',
            'competitive_advantage_2',
        ],
        'rufus-analysis',
    )

from __future__ import annotations

import json
from typing import Any

from app.integrations.hermes_agent import call_hermes_agent_json
from app.services.hermes_validation import require_keys


def filter_keywords(payload: dict) -> dict[str, Any]:
    prompt = (
        '你执行 keyword-filtering skill。\n\n'
        '输入数据：\n'
        f'{json.dumps(payload, ensure_ascii=False, indent=2)}\n\n'
        '输出要求：\n'
        '1. 必须返回 JSON 对象。\n'
        '2. summary 必须包含 total/kept/removed。\n'
        '3. classification 必须包含 traffic、attribute_material、attribute_size、attribute_scene、attribute_audience、attribute_function、unsure。\n'
        '4. placement_strategy 必须包含 title_front、bullet_top2、bullet_mid_bottom、description、search_terms、qa。\n'
        '5. traffic 只放"产品是什么"的核心流量词；attribute_* 放修饰词；unsure 放相关性不确定词；removed 放明显不相关或错误词。\n'
        '6. 核心流量词、超高搜索热度特征词 → 标题前部、五点前两条、主图文案。\n'
        '7. 重要属性词、相关长尾词 → 五点中后部、产品描述、ST。\n'
        '8. 相关但搜索量小的特征词、长尾词 → ST、QA。\n'
        '9. 不要输出 markdown，不要输出解释文字。'
    )
    parsed = call_hermes_agent_json(prompt)
    if isinstance(parsed, list):
        parsed = {
            'summary': {},
            'removed': [],
            'core_keywords': [],
            'classification': {
                'traffic': parsed,
                'attribute_material': [],
                'attribute_size': [],
                'attribute_scene': [],
                'attribute_audience': [],
                'attribute_function': [],
                'unsure': [],
            },
            'placement_strategy': {
                'title_front': [],
                'bullet_top2': [],
                'bullet_mid_bottom': [],
                'description': [],
                'search_terms': [],
                'qa': [],
            },
        }
    if not isinstance(parsed, dict):
        raise RuntimeError('Hermes JSON response must be an object')
    parsed.setdefault('summary', {})
    parsed.setdefault('removed', [])
    parsed.setdefault('core_keywords', [])
    parsed.setdefault('classification', {
        'traffic': [],
        'attribute_material': [],
        'attribute_size': [],
        'attribute_scene': [],
        'attribute_audience': [],
        'attribute_function': [],
        'unsure': [],
    })
    parsed.setdefault('placement_strategy', {
        'title_front': [],
        'bullet_top2': [],
        'bullet_mid_bottom': [],
        'description': [],
        'search_terms': [],
        'qa': [],
    })
    return require_keys(parsed, ['summary', 'removed', 'core_keywords', 'classification', 'placement_strategy'], 'keyword-filtering')

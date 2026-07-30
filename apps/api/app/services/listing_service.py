"""Listing generation service - calls Hermes Agent AI skills."""

from __future__ import annotations

import json
from uuid import uuid4

from app.integrations.hermes_agent import call_hermes_agent_json
from app.schemas.listing import ListingGenerateRequest, ListingGenerateResponse, ListingResult


def parse_keywords_from_text(text: str) -> tuple[list[str], int]:
    rows = [line.strip() for line in text.splitlines() if line.strip()]
    seen: set[str] = set()
    keywords: list[str] = []
    for row in rows:
        keyword = row.split(',')[0].strip()
        key = keyword.lower()
        if keyword and key not in seen:
            seen.add(key)
            keywords.append(keyword)
    return keywords, len(rows)


def parse_keywords_from_xlsx(content: bytes) -> tuple[list[str], int]:
    try:
        from io import BytesIO
        from openpyxl import load_workbook
    except Exception as exc:  # pragma: no cover - environment specific
        raise RuntimeError('缺少 openpyxl 依赖，无法解析 xlsx 文件') from exc

    workbook = load_workbook(filename=BytesIO(content), read_only=True, data_only=True)
    seen: set[str] = set()
    keywords: list[str] = []
    total_rows = 0
    for sheet in workbook.worksheets:
        for row in sheet.iter_rows(values_only=True):
            values = [str(cell).strip() for cell in row if cell is not None and str(cell).strip()]
            if not values:
                continue
            total_rows += 1
            keyword = values[0]
            key = keyword.lower()
            if keyword and key not in seen:
                seen.add(key)
                keywords.append(keyword)
    return keywords, total_rows


def _build_listing_prompt(body: ListingGenerateRequest) -> str:
    kw = body.keyword_analysis or {}
    keywords_result = {
        'core_keywords': [item.get('keyword', '') for item in (kw.get('core_keywords') or [])],
        'classification': kw.get('classification', {}),
        'placement_strategy': kw.get('placement_strategy', {}),
    } if body.keyword_analysis else None

    payload = {
        'product_info': {
            'product_name': body.product_name,
            'asin': body.asin,
            'market': body.market,
            'brand': body.brand,
            'category': body.category,
        },
        'product_params': {
            'material': body.material or '',
            'dimensions': body.dimensions or '',
            'features': body.features or [],
            'scenes': body.scenes or [],
        },
        'keywords_result': keywords_result,
        'review_analysis': body.review_analysis,
        'rufus_analysis': body.rufus_analysis,
        'keywords': body.keywords,
        'selling_points': body.selling_points,
        'tone': body.tone,
    }
    payload = {k: v for k, v in payload.items() if v is not None}
    if 'product_params' in payload and not any(payload['product_params'].values()):
        del payload['product_params']
    return f"""
你执行 listing-generator skill。

输入数据：
{json.dumps(payload, ensure_ascii=False, indent=2)}

要求：
1. 只输出 JSON 对象，顶层必须包含 listing 对象。
2. 如果已有 review_analysis / rufus_analysis / keywords_result，请直接使用，不要重复分析。
3. keywords_result 内部请重点使用 classification 与 placement_strategy 进行埋词。
4. 必须返回以下字段：
   - title
   - bullet_points（数组，5条）
   - description
   - search_terms 或 backend_search_terms（20个词，空格分隔，不超过240字符）
   - used_keywords

标题规范：
- 结构：[品牌] + [ABA核心大词] + [针对竞品痛点的核心改良点] + [COSMO场景] + [属性]
- 前50-60字符必须包含核心大词和改良点
- 用 with/for 介词自然串联功能
- 首字母大写，非品牌词不大写中间字母
- 控制在 180-190 字符

五点规范（严格按此执行）：
- 每条卖点前用 [BOLD KEYWORD]（英文半角方括号）加粗一个场景/体验词
- 结构：痛点 → 解决方案 → 技术支撑 → 利益
- 卖点按重要性降序排列（按评论分析好评词频降序）
- 卖点1：最大比较优势（来自Rufus competitive_advantage_1）
- 卖点2：第二大比较优势（来自Rufus competitive_advantage_2）
- 自然融入评论高频好评词和场景词
- 禁止使用中文全角括号【】——必须用英文半角方括号 [ ]

描述规范：
- 故事化场景描述，融入所有重要关键词
- 按评论分析中的 usage_scenes 频率排列场景
- 包含售后服务承诺
- 提升品牌信任感

后端搜索词规范：
- 20个词/词组，不重复标题已用的核心词
- 按相关性从高到低排列
- 空格分隔
- 不超过 240 字符

合规红线：
- 禁止使用 emoji
- 不使用夸张用语（best, #1, guaranteed）
- 不出现竞品品牌名
- 禁止使用中文全角括号【】，必须用英文半角方括号 [ ]

6. 不要输出 markdown，不要输出解释文字。
""".strip()


def generate_listing(body: ListingGenerateRequest) -> ListingGenerateResponse:
    """Generate an Amazon listing using AI (Hermes Agent skills)."""

    prompt = _build_listing_prompt(body)
    result_text = call_hermes_agent_json(prompt)
    listing_data = result_text.get('listing') or result_text

    title = listing_data.get('title', body.product_name)
    bullet_points = listing_data.get('bullet_points', [])
    description = listing_data.get('description', '')
    search_terms = listing_data.get('backend_search_terms', listing_data.get('search_terms', ''))
    used_keywords = listing_data.get('used_keywords', body.keywords[:20])
    aplus_content = listing_data.get('aplus_content')

    if isinstance(bullet_points, str):
        bullet_points = [bullet_points]

    if not isinstance(used_keywords, list):
        used_keywords = body.keywords[:20]

    return ListingGenerateResponse(
        task_id=str(uuid4()),
        status='completed',
        result=ListingResult(
            title=title,
            bullet_points=bullet_points,
            description=description,
            search_terms=search_terms,
            used_keywords=used_keywords,
            aplus_content=aplus_content,
        ),
    )

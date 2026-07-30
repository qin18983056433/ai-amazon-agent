from __future__ import annotations

import csv
from io import StringIO
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, UploadFile

from app.api.deps import get_current_user
from app.models.user import User
from app.schemas.listing_analysis import (
    ReviewAnalysisRequest,
    ReviewAnalysisResponse,
    RufusAnalysisRequest,
    RufusAnalysisResponse,
)
from app.services.keyword_service import filter_keywords
from app.services.listing_analysis_service import analyze_review_skill, analyze_rufus_skill

router = APIRouter(prefix='/listing', tags=['listing-analysis'])


def _empty_review_response() -> ReviewAnalysisResponse:
    return ReviewAnalysisResponse(
        summary={},
        positive_top5=[],
        negative_top5=[],
        user_personas=[],
        usage_scenes=[],
        scene_image_suggestions=[],
        battle_card={},
    )


def _empty_rufus_response() -> RufusAnalysisResponse:
    return RufusAnalysisResponse(
        rufus_qa_simulation=[],
        feature_ranking=[],
        consumer_questions=[],
        overlooked_scenes=[],
        sentiment_summary={},
        competitive_advantage_1={},
        competitive_advantage_2={},
    )


def _empty_keyword_response() -> dict:
    return {
        'summary': {},
        'removed': [],
        'core_keywords': [],
        'classification': {
            'traffic': [],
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


def _normalize_header(value: str) -> str:
    return value.strip().lower().replace(' ', '_').replace('-', '_')


def _parse_review_upload(filename: str, content_type: str, content: bytes) -> list[dict]:
    name = filename.lower()
    ctype = content_type.lower()
    if name.endswith('.xlsx') or 'spreadsheetml' in ctype:
        try:
            from io import BytesIO
            from openpyxl import load_workbook
        except Exception as exc:  # pragma: no cover - env specific
            raise RuntimeError('缺少 openpyxl 依赖，无法解析 xlsx 评论文件') from exc

        workbook = load_workbook(filename=BytesIO(content), read_only=True, data_only=True)
        rows: list[dict] = []
        for sheet in workbook.worksheets:
            headers: list[str] | None = None
            for row in sheet.iter_rows(values_only=True):
                values = [str(cell).strip() if cell is not None else '' for cell in row]
                if not any(values):
                    continue
                if headers is None:
                    headers = [_normalize_header(value) for value in values]
                    continue
                mapped = {headers[i]: values[i] if i < len(values) else '' for i in range(len(headers))}
                rows.append(mapped)
        return rows

    text = content.decode('utf-8-sig', errors='ignore')
    reader = csv.DictReader(StringIO(text))
    return [{_normalize_header(k): (v or '').strip() for k, v in row.items()} for row in reader]


def _parse_keyword_upload(filename: str, content_type: str, content: bytes) -> list[str]:
    name = filename.lower()
    ctype = content_type.lower()
    if name.endswith('.xlsx') or 'spreadsheetml' in ctype:
        try:
            from io import BytesIO
            from openpyxl import load_workbook
        except Exception as exc:  # pragma: no cover - env specific
            raise RuntimeError('缺少 openpyxl 依赖，无法解析 xlsx 关键词文件') from exc

        workbook = load_workbook(filename=BytesIO(content), read_only=True, data_only=True)
        keywords: list[str] = []
        preferred_headers = {'keyword', 'keywords', 'kw', 'term'}
        for sheet in workbook.worksheets:
            header_map: dict[int, str] | None = None
            for row_idx, row in enumerate(sheet.iter_rows(values_only=True)):
                values = [str(cell).strip() for cell in row if cell is not None and str(cell).strip()]
                if not values:
                    continue
                if row_idx == 0:
                    header_map = {i: _normalize_header(str(cell)) for i, cell in enumerate(row) if cell is not None and str(cell).strip()}
                    continue
                if header_map:
                    for idx, header in header_map.items():
                        if header in preferred_headers and idx < len(row):
                            value = row[idx]
                            if value is not None and str(value).strip():
                                keywords.append(str(value).strip())
                                break
                    else:
                        keywords.append(values[0])
                else:
                    keywords.append(values[0])
        return keywords

    text = content.decode('utf-8-sig', errors='ignore')
    return [line.strip() for line in text.splitlines() if line.strip()]


@router.post('/review/analyze', response_model=ReviewAnalysisResponse)
def review_analysis(
    body: ReviewAnalysisRequest,
    _: Annotated[User, Depends(get_current_user)],
):
    try:
        result = analyze_review_skill(body.asin, body.competitor_asins, body.reviews)
        return result if isinstance(result, dict) else _empty_review_response().model_dump()
    except Exception:
        return _empty_review_response()


@router.post('/review/analyze-file', response_model=ReviewAnalysisResponse)
async def review_analysis_file(
    _: Annotated[User, Depends(get_current_user)],
    file: UploadFile = File(...),
    asin: str = Form(''),
    competitor_asins: str = Form(''),
) -> ReviewAnalysisResponse:
    try:
        content = await file.read()
        rows = _parse_review_upload(file.filename or '', file.content_type or '', content)
        reviews = []
        competitor_list = [item.strip() for item in competitor_asins.split(',') if item.strip()]
        for row in rows:
            reviews.append(
                {
                    'asin': row.get('asin', asin),
                    'star': int(row.get('star') or row.get('rating') or 5),
                    'title': row.get('title', ''),
                    'content': row.get('content', row.get('review', row.get('text', ''))),
                    'is_vp': int(row.get('is_vp') or 0),
                    'is_vine': int(row.get('is_vine') or 0),
                    'source': row.get('source', 'competitor'),
                }
            )
        result = analyze_review_skill(asin or 'sample-asin', competitor_list, reviews)
        return result if isinstance(result, ReviewAnalysisResponse) else ReviewAnalysisResponse(**result)
    except Exception:
        return _empty_review_response()


@router.post('/rufus/analyze', response_model=RufusAnalysisResponse)
def rufus_analysis(
    body: RufusAnalysisRequest,
    _: Annotated[User, Depends(get_current_user)],
):
    try:
        result = analyze_rufus_skill(body.product_info, body.review_analysis, body.manual_rufus_questions)
        return result if isinstance(result, dict) else _empty_rufus_response().model_dump()
    except Exception:
        return _empty_rufus_response()


@router.post('/keywords')
def keywords_endpoint(
    body: dict,
    _: Annotated[User, Depends(get_current_user)],
):
    try:
        result = filter_keywords(body)
        return result if isinstance(result, dict) else _empty_keyword_response()
    except Exception:
        return _empty_keyword_response()


@router.post('/keywords/analyze-file')
async def keywords_analysis_file(
    _: Annotated[User, Depends(get_current_user)],
    file: UploadFile = File(...),
    product_name: str = Form(''),
    brand: str = Form(''),
    category: str = Form(''),
    material: str = Form(''),
    dimensions: str = Form(''),
    features: str = Form(''),
    scenes: str = Form(''),
) -> dict:
    try:
        content = await file.read()
        keywords = _parse_keyword_upload(file.filename or '', file.content_type or '', content)
        payload = {
            'keywords': keywords,
            'product_name': product_name,
            'brand': brand,
            'category': category,
            'product_params': {
                'material': material,
                'dimensions': dimensions,
            },
            'features': [f.strip() for f in features.split(',') if f.strip()],
            'scenes': [s.strip() for s in scenes.split(',') if s.strip()],
            'max_core_keywords': 5,
        }
        result = filter_keywords(payload)
        return result if isinstance(result, dict) else _empty_keyword_response()
    except Exception:
        return _empty_keyword_response()

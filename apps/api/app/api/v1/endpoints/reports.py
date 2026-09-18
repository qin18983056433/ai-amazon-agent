from __future__ import annotations

from typing import Annotated

import requests
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status

from app.api.deps import require_module_access
from app.core.config import get_settings
from app.models.user import User


router = APIRouter(prefix='/reports', tags=['reports'])
require_reports = require_module_access('reports')


def _person_for(user: User) -> str:
    person = (user.report_person_name or '').strip()
    if not person:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail='当前账号尚未关联日报人员，请联系管理员配置',
        )
    return person


def _upstream_get(path: str, authorization: str, params: dict | None = None) -> requests.Response:
    settings = get_settings()
    try:
        response = requests.get(
            f'{settings.reports_service_base_url_stripped}{path}',
            params=params,
            headers={'Authorization': authorization},
            timeout=settings.reports_service_timeout_seconds,
        )
    except requests.RequestException as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail='报告服务暂时不可用，请稍后重试',
        ) from exc
    if response.status_code >= 400:
        detail = '报告服务请求失败'
        try:
            upstream_detail = response.json().get('detail')
            if isinstance(upstream_detail, str) and upstream_detail:
                detail = upstream_detail
        except (ValueError, AttributeError):
            pass
        raise HTTPException(status_code=response.status_code, detail=detail)
    return response


def _proxy_response(response: requests.Response, *, fallback_filename: str) -> Response:
    headers: dict[str, str] = {}
    disposition = response.headers.get('Content-Disposition')
    if disposition:
        headers['Content-Disposition'] = disposition
    elif fallback_filename:
        headers['Content-Disposition'] = f'attachment; filename="{fallback_filename}"'
    return Response(
        content=response.content,
        status_code=response.status_code,
        media_type=response.headers.get('Content-Type', 'application/octet-stream'),
        headers=headers,
    )


@router.get('/persons')
def list_report_people(
    current: Annotated[User, Depends(require_reports)],
    authorization: Annotated[str, Header()] = '',
) -> dict:
    if not current.is_superuser:
        return {'persons': [_person_for(current)]}
    return _upstream_get('/api/v1/reports/persons', authorization).json()


@router.get('')
def list_reports(
    current: Annotated[User, Depends(require_reports)],
    authorization: Annotated[str, Header()] = '',
    report_type: str = Query(default='daily', pattern='^(daily|biweekly)$'),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> dict:
    if not current.is_superuser:
        _person_for(current)
    payload = _upstream_get(
        '/api/v1/reports',
        authorization,
        {'report_type': report_type, 'page': page, 'page_size': page_size},
    ).json()
    if current.is_superuser:
        return payload
    safe_fields = {
        'id', 'report_type', 'period_start', 'period_end', 'title',
        'file_size', 'marketplaces', 'created_at',
    }
    safe_items = [
        {key: value for key, value in item.items() if key in safe_fields}
        for item in payload.get('items', [])
        if isinstance(item, dict)
    ]
    return {'items': safe_items, 'total': int(payload.get('total', len(safe_items)) or 0)}


@router.get('/{report_id}/preview')
def preview_report(
    report_id: int,
    current: Annotated[User, Depends(require_reports)],
    authorization: Annotated[str, Header()] = '',
    person: str | None = None,
) -> Response:
    selected_person = person if current.is_superuser else _person_for(current)
    params = {'person': selected_person} if selected_person else None
    response = _upstream_get(f'/api/v1/reports/{report_id}/preview', authorization, params)
    return _proxy_response(response, fallback_filename=f'report_{report_id}.md')


@router.get('/{report_id}/download')
def download_report(
    report_id: int,
    current: Annotated[User, Depends(require_reports)],
    authorization: Annotated[str, Header()] = '',
) -> Response:
    if current.is_superuser:
        response = _upstream_get(f'/api/v1/reports/{report_id}/download', authorization)
    else:
        response = _upstream_get(
            f'/api/v1/reports/{report_id}/preview',
            authorization,
            {'person': _person_for(current)},
        )
    return _proxy_response(response, fallback_filename=f'report_{report_id}.md')

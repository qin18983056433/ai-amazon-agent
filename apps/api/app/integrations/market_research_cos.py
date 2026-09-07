from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

import requests

from app.core.config import get_settings


XLSX_CONTENT_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
MD_CONTENT_TYPE = 'text/markdown; charset=utf-8'
ZIP_CONTENT_TYPE = 'application/zip'


class MarketResearchCosError(RuntimeError):
    pass


def _session() -> requests.Session:
    session = requests.Session()
    session.trust_env = get_settings().market_research_cos_trust_env_proxy
    return session


def _service_post(path: str, payload: dict[str, Any]) -> dict[str, Any]:
    settings = get_settings()
    if not settings.market_research_cos_internal_token:
        raise MarketResearchCosError('MARKET_RESEARCH_COS_INTERNAL_TOKEN is not configured')
    url = f"{settings.market_research_cos_service_base_url.rstrip('/')}{path}"
    try:
        with _session() as session:
            response = session.post(
                url,
                headers={'Authorization': f'Bearer {settings.market_research_cos_internal_token}'},
                json=payload,
                timeout=settings.market_research_cos_request_timeout_seconds,
            )
            response.raise_for_status()
            data = response.json()
    except requests.HTTPError as exc:
        status_code = exc.response.status_code if exc.response is not None else 'unknown'
        detail = exc.response.text[:500] if exc.response is not None else str(exc)
        raise MarketResearchCosError(f'COS artifact service HTTP {status_code}: {detail}') from exc
    except (requests.RequestException, ValueError) as exc:
        raise MarketResearchCosError(f'COS artifact service connection failed: {exc}') from exc
    if not isinstance(data, dict):
        raise MarketResearchCosError('COS artifact service returned invalid JSON')
    return data


def _presign(items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    settings = get_settings()
    data = _service_post('/internal/artifacts/presign', {
        'expires_seconds': settings.market_research_cos_url_ttl_seconds,
        'items': items,
    })
    response_items = data.get('items')
    if not isinstance(response_items, list):
        raise MarketResearchCosError('COS artifact signing response is missing items')
    by_id = {str(item.get('id')): item for item in response_items if isinstance(item, dict)}
    missing = [str(item['id']) for item in items if str(item['id']) not in by_id]
    if missing:
        raise MarketResearchCosError(f'COS artifact signing response is incomplete: {", ".join(missing)}')
    return by_id


def _safe_suffix(filename: str) -> str:
    suffix = Path(filename).suffix.lower()
    if suffix not in {'.xlsx', '.csv'}:
        raise MarketResearchCosError('Unsupported market research input file extension')
    return suffix


def prepare_cos_transport(
    job_id: str,
    research_type: str,
    product_name: str,
    input_files: list[dict[str, Any]],
    phase: str = 'final',
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if not re.fullmatch(r'mr-[0-9a-f]{32}', job_id):
        raise MarketResearchCosError('Invalid market research job id')

    sign_requests: list[dict[str, Any]] = []
    input_specs: list[tuple[dict[str, Any], str, str, str]] = []
    for item in input_files:
        file_id = str(item.get('file_id') or '')
        if not re.fullmatch(r'mrf-[0-9a-f]{32}', file_id):
            raise MarketResearchCosError('Invalid market research input file id')
        suffix = _safe_suffix(str(item.get('original_name') or ''))
        object_key = f'market-research/{job_id}/inputs/{file_id}{suffix}'
        put_id = f'input-put:{file_id}'
        get_id = f'input-get:{file_id}'
        content_type = str(item.get('content_type') or 'application/octet-stream')
        sign_requests.extend([
            {'id': put_id, 'object_key': object_key, 'method': 'PUT', 'content_type': content_type},
            {'id': get_id, 'object_key': object_key, 'method': 'GET', 'filename': item.get('original_name')},
        ])
        input_specs.append((item, object_key, put_id, get_id))

    if phase not in {'clean', 'research', 'final', 'selection_raw', 'selection_clean', 'selection_data_review', 'selection_rule_prompt'}:
        raise MarketResearchCosError('Unsupported market research artifact phase')
    report_label = '运营市场调研' if research_type == 'operations' else '选品市场准入分析'
    if phase == 'selection_raw':
        report_names = {'raw_xlsx': f'{product_name}_原始市场数据.xlsx'}
        report_types = {'raw_xlsx': XLSX_CONTENT_TYPE}
        object_names = {'raw_xlsx': 'raw.xlsx'}
    elif phase in {'clean', 'selection_clean'}:
        report_names = {'cleaned_xlsx': f'{product_name}_清洗后数据.xlsx'}
        report_types = {'cleaned_xlsx': XLSX_CONTENT_TYPE}
        object_names = {'cleaned_xlsx': 'cleaned.xlsx'}
    elif phase == 'selection_data_review':
        report_names = {'review_xlsx': f'{product_name}_待人工审核数据汇总.xlsx'}
        report_types = {'review_xlsx': XLSX_CONTENT_TYPE}
        object_names = {'review_xlsx': 'review.xlsx'}
    elif phase == 'selection_rule_prompt':
        report_names = {}
        report_types = {}
        object_names = {}
    elif phase == 'research':
        report_names = {
            'review_xlsx': f'{product_name}_待人工审核数据汇总.xlsx',
            'xlsx': f'{product_name}_{report_label}.xlsx',
            'md': f'{product_name}_{report_label}.md',
        }
        report_types = {'review_xlsx': XLSX_CONTENT_TYPE, 'xlsx': XLSX_CONTENT_TYPE, 'md': MD_CONTENT_TYPE}
        object_names = {'review_xlsx': 'review.xlsx', 'xlsx': 'report.xlsx', 'md': 'report.md'}
    elif phase == 'final' and research_type == 'product_selection':
        report_names = {'xlsx': f'{product_name}_{report_label}.xlsx', 'report_zip': f'{product_name}_{report_label}_Markdown报告.zip'}
        report_types = {'xlsx': XLSX_CONTENT_TYPE, 'report_zip': ZIP_CONTENT_TYPE}
        object_names = {'xlsx': 'report.xlsx', 'report_zip': 'report.zip'}
    else:
        report_names = {'xlsx': f'{product_name}_{report_label}.xlsx', 'md': f'{product_name}_{report_label}.md'}
        report_types = {'xlsx': XLSX_CONTENT_TYPE, 'md': MD_CONTENT_TYPE}
        object_names = {'xlsx': 'report.xlsx', 'md': 'report.md'}
    for format_name in report_names:
        sign_requests.append({
            'id': f'report-put:{format_name}',
            'object_key': f'market-research/{job_id}/reports/{object_names[format_name]}',
            'method': 'PUT',
            'content_type': report_types[format_name],
        })

    signed = _presign(sign_requests)
    hermes_files: list[dict[str, Any]] = []
    for item, object_key, put_id, get_id in input_specs:
        local_path = Path(str(item.get('source_path') or item.get('stored_path') or '')).resolve()
        if not local_path.is_file():
            raise MarketResearchCosError(f'Market research input file is unavailable: {item.get("original_name") or item.get("file_id")}')
        content = local_path.read_bytes()
        if len(content) != int(item.get('size_bytes') or 0):
            raise MarketResearchCosError(f'Market research input size check failed: {item.get("original_name")}')
        if hashlib.sha256(content).hexdigest() != str(item.get('sha256') or '').lower():
            raise MarketResearchCosError(f'Market research input SHA-256 check failed: {item.get("original_name")}')
        put_target = signed[put_id]
        headers = put_target.get('headers') if isinstance(put_target.get('headers'), dict) else {}
        try:
            with _session() as session:
                response = session.put(
                    str(put_target['url']),
                    data=content,
                    headers={str(key): str(value) for key, value in headers.items()},
                    timeout=get_settings().market_research_cos_request_timeout_seconds,
                )
                response.raise_for_status()
        except requests.RequestException as exc:
            status_code = exc.response.status_code if isinstance(exc, requests.HTTPError) and exc.response is not None else 'connection'
            raise MarketResearchCosError(f'Failed to upload market research input to private COS ({status_code})') from exc

        get_target = signed[get_id]
        hermes_files.append({
            key: item.get(key)
            for key in ('file_id', 'role', 'original_name', 'content_type', 'size_bytes', 'sha256')
        } | {
            'download_url': get_target['url'],
            'expires_at': get_target['expires_at'],
        })

    upload_targets = []
    for format_name in report_names:
        target = signed[f'report-put:{format_name}']
        upload_targets.append({
            'type': format_name,
            'filename': report_names[format_name],
            'object_key': target['object_key'],
            'method': 'PUT',
            'upload_url': target['url'],
            'headers': target.get('headers') or {'Content-Type': report_types[format_name]},
            'expires_at': target['expires_at'],
        })
    return hermes_files, upload_targets


def verify_cos_artifacts(job_id: str, result: dict[str, Any], phase: str = 'final') -> None:
    def reject_sensitive_transport_fields(value: Any) -> None:
        if isinstance(value, dict):
            for key, nested in value.items():
                if str(key).lower() in {'upload_url', 'download_url', 'local_path', 'stored_path', 'source_path'} and nested:
                    raise MarketResearchCosError('Hermes result contains a forbidden signed URL or server path')
                reject_sensitive_transport_fields(nested)
        elif isinstance(value, list):
            for nested in value:
                reject_sensitive_transport_fields(nested)

    reject_sensitive_transport_fields(result)
    manifest = result.get('artifacts') or result.get('artifact_manifest')
    if phase == 'selection_raw':
        expected_keys = {'raw_xlsx': f'market-research/{job_id}/reports/raw.xlsx'}
    elif phase in {'clean', 'selection_clean'}:
        expected_keys = {'cleaned_xlsx': f'market-research/{job_id}/reports/cleaned.xlsx'}
    elif phase in {'data_review', 'selection_data_review'}:
        expected_keys = {'review_xlsx': f'market-research/{job_id}/reports/review.xlsx'}
    elif phase == 'selection_rule_prompt':
        expected_keys = {}
    elif phase == 'final':
        expected_keys = {'xlsx': f'market-research/{job_id}/reports/report.xlsx', 'report_zip': f'market-research/{job_id}/reports/report.zip'}
    else:
        expected_keys = {'xlsx': f'market-research/{job_id}/reports/report.xlsx', 'md': f'market-research/{job_id}/reports/report.md'}
    if not isinstance(manifest, list) or len(manifest) != len(expected_keys):
        raise MarketResearchCosError('Hermes returned an incomplete COS artifact set for the current workflow stage')
    normalized: dict[str, dict[str, Any]] = {}
    for item in manifest:
        if not isinstance(item, dict):
            raise MarketResearchCosError('Hermes returned an invalid COS artifact manifest item')
        if any(item.get(key) for key in ('local_path', 'download_url', 'upload_url')):
            raise MarketResearchCosError('Hermes COS artifact manifest contains a forbidden path or signed URL')
        raw_type = str(item.get('type') or '').lower()
        format_name = 'md' if raw_type == 'markdown' else raw_type
        if format_name not in expected_keys or format_name in normalized:
            raise MarketResearchCosError('Hermes COS artifact types are incomplete or duplicated')
        if str(item.get('storage') or '').lower() != 'cos':
            raise MarketResearchCosError('Hermes artifact storage must be cos')
        if str(item.get('object_key') or '') != expected_keys[format_name]:
            raise MarketResearchCosError('Hermes artifact object key does not match the assigned upload target')
        sha256 = str(item.get('sha256') or '').lower()
        if not re.fullmatch(r'[0-9a-f]{64}', sha256) or int(item.get('size_bytes') or 0) <= 0:
            raise MarketResearchCosError('Hermes artifact size or SHA-256 is invalid')
        normalized[format_name] = item
    _service_post('/internal/artifacts/verify', {'items': [
        {
            'object_key': expected_keys[format_name],
            'size_bytes': int(normalized[format_name]['size_bytes']),
            'sha256': str(normalized[format_name]['sha256']).lower(),
        }
        for format_name in expected_keys
    ]})


def create_cos_download_url(item: dict[str, Any]) -> str:
    object_key = str(item.get('object_key') or '')
    filename = str(item.get('filename') or Path(object_key).name)
    signed = _presign([{
        'id': 'download',
        'object_key': object_key,
        'method': 'GET',
        'filename': filename,
    }])
    return str(signed['download']['url'])

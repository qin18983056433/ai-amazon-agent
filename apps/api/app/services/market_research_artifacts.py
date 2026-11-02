from __future__ import annotations

import hashlib
import tempfile
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.models.market_research import MarketResearchJob


class ArtifactUnavailableError(RuntimeError):
    pass


def download_urls(job_id: str, review_stage: str | None = None, research_type: str | None = None) -> dict[str, str]:
    base = f'/api/v1/market-research/jobs/{job_id}/download'
    if review_stage == 'data_review':
        return {'review_xlsx': f'{base}/review_xlsx'}
    if review_stage == 'raw_data_ready':
        return {'raw_xlsx': f'{base}/raw_xlsx'}
    if review_stage:
        return {'cleaned_xlsx': f'{base}/cleaned_xlsx'}
    report_format = 'report_zip' if research_type == 'product_selection' else 'md'
    return {'xlsx': f'{base}/xlsx', report_format: f'{base}/{report_format}'}


def _manifest_items(result: dict[str, Any]) -> list[dict[str, Any]]:
    # New Hermes responses can contain both fields: ``artifacts`` is the
    # storage manifest, while ``artifact_manifest`` is a display-oriented
    # compatibility list without COS object keys. Prefer storage records but
    # retain the legacy list so old shared-directory jobs remain downloadable.
    items: list[dict[str, Any]] = []
    for field_name in ('artifacts', 'artifact_manifest'):
        manifest = result.get(field_name)
        if isinstance(manifest, list):
            items.extend(item for item in manifest if isinstance(item, dict))
    return items


def _job_manifest_items(job: MarketResearchJob, format_name: str) -> list[dict[str, Any]]:
    result = job.result_json if isinstance(job.result_json, dict) else {}
    items = _manifest_items(result)
    # A rejected accept_data_review response intentionally has no artifact. The
    # previously verified review.xlsx remains the authoritative file the user
    # must correct, so keep it downloadable without treating the rejection as
    # a newly produced artifact.
    if format_name == 'review_xlsx':
        request = job.request_json if isinstance(job.request_json, dict) else {}
        previous_result = request.get('previous_result')
        if isinstance(previous_result, dict):
            items.extend(_manifest_items(previous_result))
    return items


def cos_artifact(job: MarketResearchJob, format_name: str) -> dict[str, Any] | None:
    if format_name not in {'xlsx', 'md', 'report_zip', 'raw_xlsx', 'cleaned_xlsx', 'review_xlsx'}:
        raise ValueError('Unsupported market research artifact format')
    expected_types = {'xlsx'} if format_name == 'xlsx' else ({format_name} if format_name in {'report_zip', 'raw_xlsx', 'cleaned_xlsx', 'review_xlsx'} else {'md', 'markdown'})
    expected_names = {'xlsx': 'report.xlsx', 'md': 'report.md', 'report_zip': 'report.zip', 'raw_xlsx': 'raw.xlsx', 'cleaned_xlsx': 'cleaned.xlsx', 'review_xlsx': 'review.xlsx'}
    for item in _job_manifest_items(job, format_name):
        if str(item.get('type') or '').lower() not in expected_types:
            continue
        if str(item.get('storage') or '').lower() != 'cos':
            continue
        object_key = str(item.get('object_key') or '')
        expected_key = f'market-research/{job.id}/reports/{expected_names[format_name]}'
        if object_key != expected_key:
            continue
        if int(item.get('size_bytes') or 0) <= 0:
            continue
        expected_sha = str(item.get('sha256') or '').lower()
        if len(expected_sha) != 64 or any(char not in '0123456789abcdef' for char in expected_sha):
            continue
        return item
    return None


def _verified_hermes_artifact(job: MarketResearchJob, format_name: str) -> Path | None:
    expected_types = {'xlsx'} if format_name == 'xlsx' else ({format_name} if format_name in {'report_zip', 'raw_xlsx', 'cleaned_xlsx', 'review_xlsx'} else {'md', 'markdown'})
    settings = get_settings()
    remote_root = settings.market_research_hermes_artifact_dir.rstrip('/\\')
    mirror_root = settings.market_research_artifact_mirror_dir.strip()

    for item in _job_manifest_items(job, format_name):
        if str(item.get('type') or '').lower() not in expected_types:
            continue
        raw_path = str(item.get('local_path') or '')
        if not raw_path:
            continue

        candidate: Path | None = None
        direct = Path(raw_path)
        if direct.is_file() and remote_root:
            allowed_root = Path(remote_root).expanduser().resolve()
            resolved = direct.resolve()
            if resolved == allowed_root or allowed_root in resolved.parents:
                candidate = resolved
        elif mirror_root and remote_root:
            normalized = raw_path.replace('\\', '/')
            normalized_root = remote_root.replace('\\', '/')
            if normalized == normalized_root or normalized.startswith(normalized_root + '/'):
                relative = normalized[len(normalized_root):].lstrip('/')
                mirror = Path(mirror_root).expanduser().resolve()
                mapped = (mirror / Path(relative)).resolve()
                if (mapped == mirror or mirror in mapped.parents) and mapped.is_file():
                    candidate = mapped

        if candidate is None:
            continue
        size = candidate.stat().st_size
        if item.get('size_bytes') is not None and int(item['size_bytes']) != size:
            continue
        expected_sha = str(item.get('sha256') or '').lower()
        if expected_sha and hashlib.sha256(candidate.read_bytes()).hexdigest() != expected_sha:
            continue
        return candidate
    return None


def ensure_artifact(job: MarketResearchJob, format_name: str) -> Path:
    if format_name not in {'xlsx', 'md', 'report_zip', 'raw_xlsx', 'cleaned_xlsx', 'review_xlsx'}:
        raise ValueError('Unsupported market research artifact format')
    if not isinstance(job.result_json, dict) or not job.result_json:
        raise ArtifactUnavailableError('调研结果尚未生成，无法下载报告。')

    path = _verified_hermes_artifact(job, format_name)
    if path is not None:
        return path

    if _job_manifest_items(job, format_name):
        downloaded = _download_from_cos(job, format_name)
        if downloaded is not None:
            return downloaded
        raise ArtifactUnavailableError(
            'Hermes 已生成报告，但 FastAPI 读不到产物，COS 自动下载也失败。'
            '请检查 COS 服务是否可达，或配置 MARKET_RESEARCH_ARTIFACT_MIRROR_DIR 映射 /home/leping/.hermes/artifacts。'
        )
    raise ArtifactUnavailableError('Hermes 本次结果没有返回 artifact_manifest，请修复对应 Skill 后重新运行调研任务。')


def _cos_cache_root() -> Path:
    settings = get_settings()
    configured = str(getattr(settings, 'market_research_artifact_mirror_dir', '') or '').strip()
    root = Path(configured).expanduser() if configured else Path(tempfile.gettempdir()) / 'market-research-artifacts'
    root.mkdir(parents=True, exist_ok=True)
    return root


def _download_from_cos(job: MarketResearchJob, format_name: str) -> Path | None:
    """按 manifest 的 object_key 生成签名链接，下载到缓存目录并校验 size/sha256。"""
    expected_types = {'xlsx'} if format_name == 'xlsx' else ({format_name} if format_name in {'report_zip', 'raw_xlsx', 'cleaned_xlsx', 'review_xlsx'} else {'md', 'markdown'})
    try:
        import requests

        from app.integrations.market_research_cos import create_cos_download_url
    except Exception:  # noqa: BLE001
        return None
    settings = get_settings()
    timeout = max(30, int(getattr(settings, 'market_research_cos_request_timeout_seconds', 180)))
    for item in _job_manifest_items(job, format_name):
        if str(item.get('type') or '').lower() not in expected_types:
            continue
        if not str(item.get('object_key') or '').strip():
            continue
        try:
            response = requests.get(create_cos_download_url(item), timeout=timeout)
            response.raise_for_status()
            payload = response.content
        except Exception:  # noqa: BLE001
            continue
        expected_size = item.get('size_bytes')
        if expected_size is not None and int(expected_size) != len(payload):
            continue
        expected_sha = str(item.get('sha256') or '').lower()
        if expected_sha and hashlib.sha256(payload).hexdigest() != expected_sha:
            continue
        suffix = Path(str(item.get('filename') or 'report.xlsx')).suffix or '.xlsx'
        cache_dir = _cos_cache_root() / str(job.id or 'unknown')
        cache_dir.mkdir(parents=True, exist_ok=True)
        target = cache_dir / f'{format_name}{suffix}'
        temporary = target.with_suffix(target.suffix + '.part')
        temporary.write_bytes(payload)
        temporary.replace(target)
        return target
    return None

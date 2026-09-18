from __future__ import annotations

import base64
import json
import os
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

import requests
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.market_research import MarketResearchJob
from app.models.skill_release import SkillRelease, SkillRuntimeState
from app.models.user import User
from app.services.skill_catalog import SKILL_CATALOG, get_skill_detail
from app.services.skill_drafts import get_draft, validate_draft


RESEARCH_TYPE_TO_SKILL = {
    'operations': 'market-operations-research',
    'product_selection': 'market-product-selection-research',
}
SKILL_TO_RESEARCH_TYPE = {value: key for key, value in RESEARCH_TYPE_TO_SKILL.items()}
_TASK_PUBLISH_GATE = threading.RLock()
_publish_operation: dict[str, str] = {}


class SkillManagerError(RuntimeError):
    pass


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def skill_for_research_type(research_type: str) -> str:
    try:
        return RESEARCH_TYPE_TO_SKILL[research_type]
    except KeyError as exc:
        raise ValueError('未知的市场调研类型') from exc


@contextmanager
def market_task_admission(research_type: str) -> Iterator[str]:
    """Serialize task admission with a publish/rollback cutover.

    The lock is intentionally process-wide. Production runs one API worker; the
    database audit record remains the source of truth across restarts.
    """
    skill_name = skill_for_research_type(research_type)
    with _TASK_PUBLISH_GATE:
        if skill_name in _publish_operation:
            raise ValueError('该调研智能体正在发布或回滚，请稍后再提交任务')
        yield skill_name


def publish_gate_status() -> dict[str, str]:
    with _TASK_PUBLISH_GATE:
        return dict(_publish_operation)


def _manager_request(method: str, path: str, *, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    settings = get_settings()
    if not settings.skill_manager_internal_token:
        raise SkillManagerError('Hermes Skill Manager 尚未配置，正式 Skill 未发生变化')
    url = f'{settings.skill_manager_base_url.rstrip("/")}{path}'
    try:
        response = requests.request(
            method,
            url,
            json=payload,
            headers={'Authorization': f'Bearer {settings.skill_manager_internal_token}'},
            timeout=settings.skill_manager_timeout_seconds,
        )
    except requests.RequestException as exc:
        raise SkillManagerError(f'Hermes Skill Manager 连接失败：{exc}') from exc
    if not response.ok:
        try:
            detail = response.json().get('detail')
        except ValueError:
            detail = response.text[:500]
        raise SkillManagerError(f'Hermes Skill Manager 返回 HTTP {response.status_code}：{detail or "未知错误"}')
    try:
        value = response.json()
    except ValueError as exc:
        raise SkillManagerError('Hermes Skill Manager 返回了无效 JSON') from exc
    if not isinstance(value, dict):
        raise SkillManagerError('Hermes Skill Manager 返回结构无效')
    return value


def manager_status(skill_name: str) -> dict[str, Any]:
    if skill_name not in SKILL_CATALOG:
        raise KeyError('Skill not found')
    return _manager_request('GET', f'/v1/skills/{skill_name}/status')


def manager_versions(skill_name: str) -> list[dict[str, Any]]:
    if skill_name not in SKILL_CATALOG:
        raise KeyError('Skill not found')
    value = _manager_request('GET', f'/v1/skills/{skill_name}/versions')
    items = value.get('items')
    return items if isinstance(items, list) else []


def _active_jobs(db: Session, skill_name: str) -> int:
    research_type = SKILL_TO_RESEARCH_TYPE[skill_name]
    return db.query(MarketResearchJob).filter(
        MarketResearchJob.research_type == research_type,
        MarketResearchJob.status.in_(['queued', 'running']),
    ).count()


def _new_release(
    db: Session,
    skill_name: str,
    action: str,
    admin: User,
    change_note: str,
    source_version_id: str | None = None,
    target_version_id: str | None = None,
) -> SkillRelease:
    item = SkillRelease(
        id=f'sr-{uuid.uuid4().hex}',
        skill_name=skill_name,
        action=action,
        source_version_id=source_version_id,
        target_version_id=target_version_id,
        status='validating',
        created_by=admin.id,
        created_by_name=admin.username,
        change_note=change_note.strip(),
        git_status='pending',
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


def _write_git_outbox(release: SkillRelease, payload: dict[str, Any]) -> str:
    root = Path(get_settings().skill_management_root).expanduser().resolve() / 'git-outbox' / release.id
    root.mkdir(parents=True, exist_ok=False)
    safe_payload = {
        'release_id': release.id,
        'skill_name': release.skill_name,
        'action': release.action,
        'source_version_id': release.source_version_id,
        'target_version_id': release.target_version_id,
        'change_note': release.change_note,
        'created_by': release.created_by_name,
        'created_at': release.created_at.isoformat() if release.created_at else _utcnow().isoformat(),
        'runtime_version': payload.get('version_id'),
        'runtime_sha256': payload.get('sha256'),
        'git_sync': 'pending_ci',
    }
    temporary = root / '.manifest.json.tmp'
    for item in payload.get('active_files') or []:
        if not isinstance(item, dict):
            continue
        relative = str(item.get('path') or '').replace('\\', '/')
        if relative != 'SKILL.md' and not (relative.startswith('references/') and '/' not in relative[len('references/'):]):
            continue
        content = str(item.get('content') or '')
        if __import__('hashlib').sha256(content.encode('utf-8')).hexdigest() != str(item.get('sha256') or ''):
            raise SkillManagerError('Git 待同步文件完整性校验失败')
        output = root / 'files' / Path(*relative.split('/'))
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(content, encoding='utf-8')
    temporary.write_text(json.dumps(safe_payload, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(temporary, root / 'manifest.json')
    return str(root)


def _update_runtime_state(db: Session, skill_name: str, result: dict[str, Any], admin: User) -> None:
    version_id = str(result.get('version_id') or result.get('active_version_id') or '')
    sha256 = str(result.get('sha256') or result.get('active_sha256') or '')
    if not version_id or len(sha256) != 64:
        raise SkillManagerError('发布服务没有返回可审计的版本号和 SHA-256')
    state = db.query(SkillRuntimeState).filter(SkillRuntimeState.skill_name == skill_name).first()
    if state is None:
        state = SkillRuntimeState(skill_name=skill_name, version_id=version_id, sha256=sha256)
    state.version_id = version_id
    state.sha256 = sha256
    state.published_by = admin.id
    state.published_by_name = admin.username
    state.published_at = _utcnow()
    db.add(state)


def _persist_active_snapshot(skill_name: str, result: dict[str, Any]) -> None:
    files = result.get('active_files')
    if not isinstance(files, list) or not files:
        raise SkillManagerError('发布服务没有返回可验证的活动 Markdown 快照')
    management = Path(get_settings().skill_management_root).expanduser().resolve() / skill_name
    target = management / 'active'
    temporary = management / f'.active-{uuid.uuid4().hex}.tmp'
    temporary.mkdir(parents=True, exist_ok=False)
    try:
        for item in files:
            if not isinstance(item, dict):
                raise SkillManagerError('活动快照包含无效文件记录')
            relative = str(item.get('path') or '').replace('\\', '/')
            content = str(item.get('content') or '')
            expected = str(item.get('sha256') or '')
            if relative != 'SKILL.md' and not (relative.startswith('references/') and '/' not in relative[len('references/'):]):
                raise SkillManagerError('活动快照包含非白名单文件')
            if __import__('hashlib').sha256(content.encode('utf-8')).hexdigest() != expected:
                raise SkillManagerError('活动快照文件完整性校验失败')
            path = temporary / 'files' / Path(*relative.split('/'))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding='utf-8')
        manifest = {
            'skill_name': skill_name,
            'version_id': result.get('version_id') or result.get('active_version_id'),
            'sha256': result.get('sha256') or result.get('active_sha256'),
            'recorded_at': _utcnow().isoformat(),
        }
        (temporary / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
        previous = management / f'.active-previous-{uuid.uuid4().hex}'
        if target.exists():
            os.replace(target, previous)
        os.replace(temporary, target)
        if previous.exists():
            __import__('shutil').rmtree(previous, ignore_errors=True)
    except Exception:
        if temporary.exists():
            __import__('shutil').rmtree(temporary, ignore_errors=True)
        raise


def _finish_release(db: Session, release: SkillRelease, result: dict[str, Any], admin: User) -> SkillRelease:
    release.status = 'completed'
    release.from_sha256 = str(result.get('previous_sha256') or '') or None
    release.to_sha256 = str(result.get('sha256') or result.get('active_sha256') or '') or None
    release.manager_release_id = str(result.get('version_id') or result.get('active_version_id') or '') or None
    public_result = {key: value for key, value in result.items() if key != 'active_files'}
    release.result_json = public_result
    release.finished_at = _utcnow()
    local_warnings: list[str] = []
    try:
        _persist_active_snapshot(release.skill_name, result)
    except Exception as exc:
        local_warnings.append(f'活动展示快照写入失败：{exc}')
    _update_runtime_state(db, release.skill_name, result, admin)
    try:
        outbox_path = _write_git_outbox(release, result)
        public_result['git_outbox_path'] = outbox_path
    except Exception as exc:
        release.git_status = 'failed'
        local_warnings.append(f'Git 待同步清单写入失败：{exc}')
    if local_warnings:
        public_result['local_warnings'] = local_warnings
    release.result_json = public_result
    db.add(release)
    db.commit()
    db.refresh(release)
    return release


def _fail_release(db: Session, release: SkillRelease, exc: Exception) -> None:
    db.rollback()
    current = db.query(SkillRelease).filter(SkillRelease.id == release.id).first()
    if current is None:
        return
    current.status = 'failed'
    current.error_message = str(exc)[:4000]
    current.finished_at = _utcnow()
    db.add(current)
    db.commit()


def publish_draft(db: Session, skill_name: str, version_id: str, admin: User) -> SkillRelease:
    if skill_name not in SKILL_CATALOG:
        raise KeyError('Skill not found')
    draft = get_draft(skill_name, version_id)
    release = _new_release(db, skill_name, 'publish', admin, draft['change_note'], source_version_id=version_id)
    with _TASK_PUBLISH_GATE:
        if skill_name in _publish_operation:
            exc = SkillManagerError('该 Skill 已有发布或回滚操作正在执行')
            _fail_release(db, release, exc)
            raise exc
        _publish_operation[skill_name] = release.id
        try:
            validation = validate_draft(skill_name, version_id)
            if not validation['valid']:
                raise SkillManagerError('草稿离线校验未通过，禁止发布')
            active_jobs = _active_jobs(db, skill_name)
            if active_jobs:
                raise SkillManagerError(f'仍有 {active_jobs} 个运行中或排队中的任务，发布已安全取消')
            status = manager_status(skill_name)
            release.status = 'publishing'
            release.from_sha256 = str(status.get('sha256') or '') or None
            db.add(release)
            db.commit()
            result = _manager_request('POST', f'/v1/skills/{skill_name}/publish', payload={
                'operation_id': release.id,
                'expected_active_sha256': status.get('sha256'),
                'change_note': draft['change_note'],
                'actor': admin.username,
                'files': [{
                    'path': draft['file_path'],
                    'content': draft['content'],
                    'sha256': draft['content_sha256'],
                }],
            })
            return _finish_release(db, release, result, admin)
        except Exception as exc:
            _fail_release(db, release, exc)
            raise
        finally:
            _publish_operation.pop(skill_name, None)


def rollback_skill(
    db: Session,
    skill_name: str,
    target_version_id: str,
    change_note: str,
    admin: User,
) -> SkillRelease:
    if skill_name not in SKILL_CATALOG:
        raise KeyError('Skill not found')
    release = _new_release(db, skill_name, 'rollback', admin, change_note, target_version_id=target_version_id)
    with _TASK_PUBLISH_GATE:
        if skill_name in _publish_operation:
            exc = SkillManagerError('该 Skill 已有发布或回滚操作正在执行')
            _fail_release(db, release, exc)
            raise exc
        _publish_operation[skill_name] = release.id
        try:
            active_jobs = _active_jobs(db, skill_name)
            if active_jobs:
                raise SkillManagerError(f'仍有 {active_jobs} 个运行中或排队中的任务，回滚已安全取消')
            status = manager_status(skill_name)
            release.status = 'publishing'
            release.from_sha256 = str(status.get('sha256') or '') or None
            db.add(release)
            db.commit()
            result = _manager_request('POST', f'/v1/skills/{skill_name}/rollback', payload={
                'operation_id': release.id,
                'expected_active_sha256': status.get('sha256'),
                'target_version_id': target_version_id,
                'change_note': change_note,
                'actor': admin.username,
            })
            return _finish_release(db, release, result, admin)
        except Exception as exc:
            _fail_release(db, release, exc)
            raise
        finally:
            _publish_operation.pop(skill_name, None)


def release_to_dict(item: SkillRelease) -> dict[str, Any]:
    return {
        'id': item.id,
        'skill_name': item.skill_name,
        'action': item.action,
        'source_version_id': item.source_version_id,
        'target_version_id': item.target_version_id,
        'status': item.status,
        'created_by': item.created_by_name,
        'change_note': item.change_note,
        'from_sha256': item.from_sha256,
        'to_sha256': item.to_sha256,
        'manager_release_id': item.manager_release_id,
        'git_status': item.git_status,
        'error_message': item.error_message,
        'result': item.result_json,
        'created_at': item.created_at,
        'finished_at': item.finished_at,
    }


def list_releases(db: Session, skill_name: str) -> list[dict[str, Any]]:
    if skill_name not in SKILL_CATALOG:
        raise KeyError('Skill not found')
    items = db.query(SkillRelease).filter(SkillRelease.skill_name == skill_name).order_by(SkillRelease.created_at.desc()).limit(100).all()
    return [release_to_dict(item) for item in items]


def _github_request(method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    settings = get_settings()
    if not settings.skill_git_sync_enabled or not settings.skill_git_github_token:
        raise SkillManagerError('GitHub Skill 同步尚未配置；发布结果已安全保存在本地待同步清单')
    try:
        response = requests.request(
            method,
            f'https://api.github.com/repos/{settings.skill_git_repository}{path}',
            json=payload,
            headers={
                'Authorization': f'Bearer {settings.skill_git_github_token}',
                'Accept': 'application/vnd.github+json',
                'X-GitHub-Api-Version': '2022-11-28',
            },
            timeout=30,
        )
    except requests.RequestException as exc:
        raise SkillManagerError(f'GitHub 同步连接失败：{exc}') from exc
    if not response.ok:
        try:
            message = response.json().get('message')
        except ValueError:
            message = response.text[:300]
        raise SkillManagerError(f'GitHub 同步返回 HTTP {response.status_code}：{message or "未知错误"}')
    if response.status_code == 204:
        return {}
    try:
        value = response.json()
    except ValueError as exc:
        raise SkillManagerError('GitHub 同步返回了无效 JSON') from exc
    if not isinstance(value, dict):
        raise SkillManagerError('GitHub 同步返回结构无效')
    return value


def sync_release_to_github(db: Session, release_id: str, skill_name: str) -> SkillRelease:
    if skill_name not in SKILL_CATALOG:
        raise KeyError('Skill not found')
    release = db.query(SkillRelease).filter(
        SkillRelease.id == release_id,
        SkillRelease.skill_name == skill_name,
    ).first()
    if release is None:
        raise FileNotFoundError('发布记录不存在')
    if release.status != 'completed':
        raise SkillManagerError('只有成功发布或回滚的版本可以同步 GitHub')
    if release.git_status == 'pr_created':
        return release
    settings = get_settings()
    outbox = Path(settings.skill_management_root).expanduser().resolve() / 'git-outbox' / release.id
    files_root = outbox / 'files'
    if not files_root.is_dir():
        raise SkillManagerError('Git 待同步文件不存在')
    try:
        base_ref = _github_request('GET', f'/git/ref/heads/{settings.skill_git_base_branch}')
        base_commit_sha = str((base_ref.get('object') or {}).get('sha') or '')
        if not base_commit_sha:
            raise SkillManagerError('无法解析 GitHub 基线提交')
        base_commit = _github_request('GET', f'/git/commits/{base_commit_sha}')
        base_tree_sha = str((base_commit.get('tree') or {}).get('sha') or '')
        if not base_tree_sha:
            raise SkillManagerError('无法解析 GitHub 基线文件树')
        branch = f'skill-release/{release.id}-{uuid.uuid4().hex[:6]}'
        _github_request('POST', '/git/refs', {'ref': f'refs/heads/{branch}', 'sha': base_commit_sha})
        tree_items = []
        for path in sorted(item for item in files_root.rglob('*.md') if item.is_file() and not item.is_symlink()):
            relative = path.relative_to(files_root).as_posix()
            if relative != 'SKILL.md' and not (relative.startswith('references/') and '/' not in relative[len('references/'):]):
                raise SkillManagerError('Git 待同步目录包含非白名单文件')
            content = path.read_bytes()
            blob = _github_request('POST', '/git/blobs', {'content': base64.b64encode(content).decode('ascii'), 'encoding': 'base64'})
            tree_items.append({
                'path': f'hermes-skills/{release.skill_name}/{relative}',
                'mode': '100644',
                'type': 'blob',
                'sha': blob.get('sha'),
            })
        if not tree_items:
            raise SkillManagerError('Git 待同步目录没有 Markdown 文件')
        tree = _github_request('POST', '/git/trees', {'base_tree': base_tree_sha, 'tree': tree_items})
        commit = _github_request('POST', '/git/commits', {
            'message': f'skill({release.skill_name}): {release.change_note}\n\nRelease: {release.id}',
            'tree': tree.get('sha'),
            'parents': [base_commit_sha],
        })
        _github_request('PATCH', f'/git/refs/heads/{branch}', {'sha': commit.get('sha'), 'force': False})
        pull = _github_request('POST', '/pulls', {
            'title': f'Skill 发布同步：{release.change_note}',
            'head': branch,
            'base': settings.skill_git_base_branch,
            'body': f'由 Skill 发布审计记录 `{release.id}` 生成。\n\n运行版本：`{release.manager_release_id or "unknown"}`。',
        })
        release.git_status = 'pr_created'
        release.result_json = {**(release.result_json or {}), 'github_pull_url': pull.get('html_url'), 'github_branch': branch}
        release.error_message = None
        db.add(release)
        db.commit()
        db.refresh(release)
        return release
    except Exception as exc:
        db.rollback()
        current = db.query(SkillRelease).filter(SkillRelease.id == release_id, SkillRelease.skill_name == skill_name).first()
        if current is not None:
            current.git_status = 'failed'
            current.result_json = {**(current.result_json or {}), 'git_error': str(exc)[:1000]}
            db.add(current)
            db.commit()
        raise


def runtime_identity(db: Session, research_type: str) -> tuple[str, str, str]:
    skill_name = skill_for_research_type(research_type)
    state = db.query(SkillRuntimeState).filter(SkillRuntimeState.skill_name == skill_name).first() if hasattr(db, 'query') else None
    if state is not None:
        return skill_name, state.version_id, state.sha256
    detail = get_skill_detail(skill_name)
    return skill_name, detail['version'], detail['sha256']

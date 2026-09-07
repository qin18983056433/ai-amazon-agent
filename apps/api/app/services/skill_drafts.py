from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

from app.core.config import get_settings
from app.services.skill_catalog import MAX_VIEW_BYTES, _file_sha256, _skill_root


EDITABLE_FILE_RE = re.compile(r'^(SKILL\.md|references/[A-Za-z0-9._-]+\.md)$')
VERSION_ID_RE = re.compile(r'^(baseline-[0-9a-f]{12}|draft-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8})$')
MARKDOWN_LINK_RE = re.compile(r'!?\[[^\]]*\]\(([^)]+)\)')
SECRET_ASSIGNMENT_RE = re.compile(
    r'(?im)^\s*(?:[-*]\s*)?(?:api[_ -]?key|secret(?:[_ -]?key)?|access[_ -]?token|bearer[_ -]?token)'
    r'\s*[:=]\s*[`"\']?([A-Za-z0-9_./+\-=]{16,})'
)
_LOCK = threading.RLock()


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')


def _management_root(root: Path | None = None) -> Path:
    configured = get_settings().skill_management_root.strip()
    candidate = root or Path(configured or './data/skill-management')
    return candidate.expanduser().resolve()


def _safe_editable_path(file_path: str) -> str:
    normalized = file_path.replace('\\', '/')
    pure = PurePosixPath(normalized)
    if '\\' in file_path or not EDITABLE_FILE_RE.fullmatch(normalized) or any(part in {'', '.', '..'} for part in pure.parts):
        raise ValueError('Only SKILL.md and references/*.md can be edited')
    return pure.as_posix()


def _assert_storage_isolated(source: Path, management: Path) -> None:
    try:
        management.relative_to(source)
    except ValueError:
        return
    raise RuntimeError('Skill management storage must not be inside a Skill source directory')


def _version_root(skill_name: str, version_id: str, root: Path | None = None) -> Path:
    _skill_root(skill_name)
    if not VERSION_ID_RE.fullmatch(version_id):
        raise ValueError('Invalid Skill version id')
    base = (_management_root(root) / skill_name / 'versions').resolve()
    candidate = (base / version_id).resolve()
    if candidate.parent != base:
        raise ValueError('Invalid Skill version path')
    return candidate


def _write_json(path: Path, value: dict[str, Any]) -> None:
    temporary = path.with_name(f'.{path.name}.{uuid.uuid4().hex}.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(temporary, path)


def _copy_snapshot(source: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=False)
    for path in sorted(source.rglob('*')):
        if path.is_symlink() or '__pycache__' in path.parts or path.suffix.lower() == '.pyc':
            continue
        relative = path.relative_to(source)
        target = destination / relative
        if path.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        elif path.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)


def _commit_version_directory(temporary: Path, target: Path) -> None:
    """Atomically rename on Linux; use a manifest-last copy on Windows filesystems."""
    try:
        os.replace(temporary, target)
        return
    except PermissionError:
        if os.name != 'nt' or target.exists():
            raise
    target.mkdir(parents=False, exist_ok=False)
    try:
        for path in sorted(temporary.rglob('*')):
            relative = path.relative_to(temporary)
            if relative.as_posix() == 'manifest.json':
                continue
            destination = target / relative
            if path.is_dir():
                destination.mkdir(parents=True, exist_ok=True)
            elif path.is_file() and not path.is_symlink():
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, destination)
        manifest_temp = target / '.manifest.json.tmp'
        shutil.copy2(temporary / 'manifest.json', manifest_temp)
        os.replace(manifest_temp, target / 'manifest.json')
    except Exception:
        shutil.rmtree(target, ignore_errors=True)
        raise
    finally:
        shutil.rmtree(temporary, ignore_errors=True)


def _tree_sha256(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(
        item for item in root.rglob('*')
        if item.is_file()
        and not item.is_symlink()
        and '__pycache__' not in item.parts
        and item.suffix.lower() != '.pyc'
    ):
        relative = path.relative_to(root).as_posix()
        digest.update(relative.encode('utf-8'))
        digest.update(_file_sha256(path).encode('ascii'))
    return digest.hexdigest()


def ensure_baseline(skill_name: str, root: Path | None = None) -> dict[str, Any]:
    source = _skill_root(skill_name)
    management = _management_root(root)
    _assert_storage_isolated(source, management)
    with _LOCK:
        versions_root = management / skill_name / 'versions'
        versions_root.mkdir(parents=True, exist_ok=True)
        existing = sorted(
            path for path in versions_root.iterdir()
            if path.is_dir() and not path.is_symlink() and path.name.startswith('baseline-') and VERSION_ID_RE.fullmatch(path.name)
        )
        if existing:
            return _read_manifest(existing[0])
        source_hash = _tree_sha256(source)
        version_id = f'baseline-{source_hash[:12]}'
        target = _version_root(skill_name, version_id, root)
        if not target.exists():
            temporary = Path(tempfile.mkdtemp(prefix='.baseline-', dir=target.parent))
            try:
                _copy_snapshot(source, temporary / 'files')
                manifest = {
                    'version_id': version_id,
                    'kind': 'baseline',
                    'status': 'archived',
                    'skill_name': skill_name,
                    'file_path': None,
                    'created_at': _now(),
                    'created_by': 'system',
                    'change_note': '第二期启用时自动归档的不可变初始版本',
                    'base_version': version_id,
                    'base_sha256': source_hash,
                    'content_sha256': None,
                    'validation': None,
                }
                _write_json(temporary / 'manifest.json', manifest)
                _commit_version_directory(temporary, target)
            except Exception:
                shutil.rmtree(temporary, ignore_errors=True)
                raise
        return _read_manifest(target)


def _read_manifest(version_root: Path) -> dict[str, Any]:
    manifest_path = version_root / 'manifest.json'
    if not manifest_path.is_file() or manifest_path.is_symlink():
        raise FileNotFoundError('Skill version manifest is unavailable')
    value = json.loads(manifest_path.read_text(encoding='utf-8'))
    if value.get('version_id') != version_root.name:
        raise ValueError('Skill version manifest does not match its directory')
    return value


def list_versions(skill_name: str, root: Path | None = None) -> list[dict[str, Any]]:
    ensure_baseline(skill_name, root)
    versions_root = _management_root(root) / skill_name / 'versions'
    items: list[dict[str, Any]] = []
    for path in versions_root.iterdir():
        if path.is_dir() and not path.is_symlink() and VERSION_ID_RE.fullmatch(path.name):
            items.append(_read_manifest(path))
    return sorted(items, key=lambda item: (item['kind'] != 'baseline', item['created_at']), reverse=True)


def create_draft(
    skill_name: str,
    file_path: str,
    content: str,
    base_sha256: str,
    change_note: str,
    created_by: str,
    root: Path | None = None,
) -> dict[str, Any]:
    relative = _safe_editable_path(file_path)
    encoded = content.encode('utf-8')
    if not content.strip() or len(encoded) > MAX_VIEW_BYTES or '\x00' in content:
        raise ValueError('Skill draft content is empty, invalid, or too large')
    if len(change_note.strip()) < 2:
        raise ValueError('Skill draft change note must contain at least 2 characters')
    source_file = _skill_root(skill_name) / Path(*PurePosixPath(relative).parts)
    if not source_file.is_file() or source_file.is_symlink():
        raise FileNotFoundError('Editable Skill file not found')
    actual_base = _file_sha256(source_file)
    if actual_base != base_sha256:
        raise RuntimeError('Skill source changed after the editor was opened; reload before saving')
    baseline = ensure_baseline(skill_name, root)
    version_id = f'draft-{datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")}-{uuid.uuid4().hex[:8]}'
    target = _version_root(skill_name, version_id, root)
    with _LOCK:
        temporary = Path(tempfile.mkdtemp(prefix='.draft-', dir=target.parent))
        try:
            draft_file = temporary / 'files' / Path(*PurePosixPath(relative).parts)
            draft_file.parent.mkdir(parents=True, exist_ok=True)
            draft_file.write_text(content, encoding='utf-8')
            manifest = {
                'version_id': version_id,
                'kind': 'draft',
                'status': 'draft',
                'skill_name': skill_name,
                'file_path': relative,
                'created_at': _now(),
                'created_by': created_by,
                'change_note': change_note.strip(),
                'base_version': baseline['version_id'],
                'base_sha256': actual_base,
                'content_sha256': hashlib.sha256(encoded).hexdigest(),
                'validation': None,
            }
            _write_json(temporary / 'manifest.json', manifest)
            _commit_version_directory(temporary, target)
        except Exception:
            shutil.rmtree(temporary, ignore_errors=True)
            raise
    return {**manifest, 'content': content}


def get_draft(skill_name: str, version_id: str, root: Path | None = None) -> dict[str, Any]:
    version_root = _version_root(skill_name, version_id, root)
    manifest = _read_manifest(version_root)
    if manifest.get('kind') != 'draft':
        raise ValueError('Requested version is not a draft')
    relative = _safe_editable_path(str(manifest.get('file_path') or ''))
    draft_file = (version_root / 'files' / Path(*PurePosixPath(relative).parts)).resolve()
    if version_root not in draft_file.parents or not draft_file.is_file() or draft_file.is_symlink():
        raise FileNotFoundError('Skill draft content is unavailable')
    content = draft_file.read_text(encoding='utf-8')
    if hashlib.sha256(content.encode('utf-8')).hexdigest() != manifest.get('content_sha256'):
        raise ValueError('Skill draft integrity check failed')
    return {**manifest, 'content': content}


def diff_draft(skill_name: str, version_id: str, root: Path | None = None) -> dict[str, Any]:
    draft = get_draft(skill_name, version_id, root)
    source_file = _skill_root(skill_name) / Path(*PurePosixPath(draft['file_path']).parts)
    source = source_file.read_text(encoding='utf-8')
    unified = ''.join(difflib.unified_diff(
        source.splitlines(keepends=True),
        draft['content'].splitlines(keepends=True),
        fromfile=f'current/{draft["file_path"]}',
        tofile=f'{version_id}/{draft["file_path"]}',
    ))
    return {
        'version_id': version_id,
        'skill_name': skill_name,
        'file_path': draft['file_path'],
        'base_sha256': draft['base_sha256'],
        'content_sha256': draft['content_sha256'],
        'unified_diff': unified,
    }


def _validate_frontmatter(skill_name: str, file_path: str, content: str, issues: list[dict[str, Any]]) -> None:
    if file_path != 'SKILL.md':
        return
    lines = content.splitlines()
    if len(lines) < 4 or lines[0].strip() != '---' or '---' not in [line.strip() for line in lines[1:]]:
        issues.append({'severity': 'error', 'code': 'frontmatter_missing', 'message': 'SKILL.md 缺少完整 YAML frontmatter', 'file_path': file_path})
        return
    end = next(index for index, line in enumerate(lines[1:], start=1) if line.strip() == '---')
    name = ''
    description = ''
    for line in lines[1:end]:
        if line.startswith('name:'):
            name = line.split(':', 1)[1].strip().strip('"\'')
        elif line.startswith('description:'):
            description = line.split(':', 1)[1].strip().strip('"\'')
    if name != skill_name:
        issues.append({'severity': 'error', 'code': 'skill_name_changed', 'message': f'frontmatter name 必须保持为 {skill_name}', 'file_path': file_path})
    if not description:
        issues.append({'severity': 'error', 'code': 'description_missing', 'message': 'frontmatter 必须保留非空 description', 'file_path': file_path})


def _validate_links(skill_name: str, file_path: str, content: str, issues: list[dict[str, Any]]) -> None:
    source_root = _skill_root(skill_name)
    parent = PurePosixPath(file_path).parent
    for raw_target in MARKDOWN_LINK_RE.findall(content):
        target = raw_target.strip().split('#', 1)[0].strip()
        if not target or target.startswith(('http://', 'https://', 'mailto:', '#')):
            continue
        normalized = PurePosixPath(parent, target)
        if normalized.is_absolute() or '..' in normalized.parts or '\\' in target:
            issues.append({'severity': 'error', 'code': 'unsafe_link', 'message': f'引用路径不安全：{raw_target}', 'file_path': file_path})
            continue
        candidate = (source_root / Path(*normalized.parts)).resolve()
        try:
            candidate.relative_to(source_root)
        except ValueError:
            issues.append({'severity': 'error', 'code': 'unsafe_link', 'message': f'引用超出 Skill 目录：{raw_target}', 'file_path': file_path})
            continue
        if not candidate.exists():
            issues.append({'severity': 'error', 'code': 'missing_reference', 'message': f'引用文件不存在：{raw_target}', 'file_path': file_path})


def validate_draft(skill_name: str, version_id: str, root: Path | None = None) -> dict[str, Any]:
    draft = get_draft(skill_name, version_id, root)
    content = draft['content']
    file_path = draft['file_path']
    issues: list[dict[str, Any]] = []
    checks = ['editable_path', 'utf8_and_size', 'frontmatter_identity', 'relative_references', 'secret_scan', 'integrity_hash']
    _validate_frontmatter(skill_name, file_path, content, issues)
    _validate_links(skill_name, file_path, content, issues)
    current_source = _skill_root(skill_name) / Path(*PurePosixPath(file_path).parts)
    if _file_sha256(current_source) != draft['base_sha256']:
        issues.append({'severity': 'error', 'code': 'source_changed', 'message': '正式镜像已发生变化，请基于最新内容重新创建草稿', 'file_path': file_path})
    if SECRET_ASSIGNMENT_RE.search(content):
        issues.append({'severity': 'error', 'code': 'possible_secret', 'message': '检测到疑似硬编码密钥或 Token，禁止进入发布流程', 'file_path': file_path})
    if len(content.splitlines()) < 3:
        issues.append({'severity': 'warning', 'code': 'very_short_content', 'message': '文件内容过短，请确认规则是否完整', 'file_path': file_path})
    result = {'valid': not any(item['severity'] == 'error' for item in issues), 'checks': checks, 'issues': issues, 'validated_at': _now()}
    version_root = _version_root(skill_name, version_id, root)
    with _LOCK:
        manifest = _read_manifest(version_root)
        manifest['validation'] = result
        _write_json(version_root / 'manifest.json', manifest)
    return result

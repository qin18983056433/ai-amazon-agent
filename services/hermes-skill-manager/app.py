from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Literal

import requests
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field


SKILLS_ROOT = Path(os.getenv('HERMES_SKILLS_ROOT', '/hermes/skills/amazon')).expanduser().resolve()
RELEASES_ROOT = Path(os.getenv('HERMES_SKILL_RELEASES_ROOT', '/hermes/releases')).expanduser().resolve()
INTERNAL_TOKEN = os.getenv('SKILL_MANAGER_INTERNAL_TOKEN', '').strip()
HERMES_RELOAD_URL = os.getenv('HERMES_RELOAD_URL', '').strip()
HERMES_HEALTH_URL = os.getenv('HERMES_HEALTH_URL', '').strip()
HERMES_CONTROL_TOKEN = os.getenv('HERMES_CONTROL_TOKEN', '').strip()
ALLOW_NOOP_RELOAD = os.getenv('ALLOW_NOOP_RELOAD', 'false').strip().lower() in {'1', 'true', 'yes', 'on'}
CONTROL_TIMEOUT_SECONDS = max(2, int(os.getenv('HERMES_CONTROL_TIMEOUT_SECONDS', '30')))
ALLOWED_SKILLS = {'market-operations-research', 'market-product-selection-research'}
EDITABLE_RE = re.compile(r'^(SKILL\.md|references/[A-Za-z0-9._-]+\.md)$')
VERSION_RE = re.compile(r'^release-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}(?:-[0-9a-f]{4})?$')
OPERATION_RE = re.compile(r'^sr-[0-9a-f]{32}$')
SECRET_RE = re.compile(
    r'(?im)^\s*(?:[-*]\s*)?(?:api[_ -]?key|secret(?:[_ -]?key)?|access[_ -]?token|bearer[_ -]?token)'
    r'\s*[:=]\s*[`"\']?([A-Za-z0-9_./+\-=]{16,})'
)
MARKDOWN_LINK_RE = re.compile(r'!?\[[^\]]*\]\(([^)]+)\)')
_LOCK = threading.RLock()
_LAST_RELOAD_STATUS = 'not_run'
_LAST_HEALTH_STATUS = 'not_run'

app = FastAPI(title='Hermes Skill Manager', version='1.0.0')


class PublishFile(BaseModel):
    path: str = Field(min_length=1, max_length=512)
    content: str = Field(min_length=1, max_length=524288)
    sha256: str = Field(pattern=r'^[0-9a-f]{64}$')


class PublishRequest(BaseModel):
    operation_id: str = Field(pattern=r'^sr-[0-9a-f]{32}$')
    expected_active_sha256: str | None = Field(default=None, pattern=r'^[0-9a-f]{64}$')
    change_note: str = Field(min_length=2, max_length=240)
    actor: str = Field(min_length=1, max_length=128)
    files: list[PublishFile] = Field(min_length=1, max_length=20)


class RollbackRequest(BaseModel):
    operation_id: str = Field(pattern=r'^sr-[0-9a-f]{32}$')
    expected_active_sha256: str | None = Field(default=None, pattern=r'^[0-9a-f]{64}$')
    target_version_id: str = Field(pattern=r'^release-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}(?:-[0-9a-f]{4})?$')
    change_note: str = Field(min_length=2, max_length=240)
    actor: str = Field(min_length=1, max_length=128)


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')


def _require_auth(authorization: str | None) -> None:
    if not INTERNAL_TOKEN:
        raise HTTPException(status_code=503, detail='Skill Manager internal token is not configured')
    if authorization != f'Bearer {INTERNAL_TOKEN}':
        raise HTTPException(status_code=401, detail='invalid internal service credential')


def _skill_root(skill_name: str) -> Path:
    if skill_name not in ALLOWED_SKILLS:
        raise HTTPException(status_code=404, detail='Skill is not managed by this service')
    candidate = (SKILLS_ROOT / skill_name).resolve()
    if candidate.parent != SKILLS_ROOT or not candidate.is_dir() or candidate.is_symlink():
        raise HTTPException(status_code=503, detail='live Skill directory is unavailable')
    return candidate


def _safe_editable_path(value: str) -> str:
    normalized = value.replace('\\', '/')
    pure = PurePosixPath(normalized)
    if '\\' in value or not EDITABLE_RE.fullmatch(normalized) or any(part in {'', '.', '..'} for part in pure.parts):
        raise HTTPException(status_code=400, detail='only SKILL.md and references/*.md can be published')
    return pure.as_posix()


def _assert_tree_safe(root: Path) -> None:
    for item in root.rglob('*'):
        if item.is_symlink():
            raise HTTPException(status_code=400, detail='Skill trees containing symlinks are not supported')


def _file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(65536), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _tree_hash(root: Path) -> str:
    _assert_tree_safe(root)
    digest = hashlib.sha256()
    for path in sorted(item for item in root.rglob('*') if item.is_file()):
        relative = path.relative_to(root).as_posix()
        digest.update(relative.encode('utf-8'))
        digest.update(_file_hash(path).encode('ascii'))
    return digest.hexdigest()


def _validate_candidate(skill_name: str, root: Path) -> None:
    _assert_tree_safe(root)
    skill_file = root / 'SKILL.md'
    if not skill_file.is_file():
        raise HTTPException(status_code=400, detail='candidate is missing SKILL.md')
    try:
        content = skill_file.read_text(encoding='utf-8')
    except UnicodeError as exc:
        raise HTTPException(status_code=400, detail='SKILL.md is not valid UTF-8') from exc
    lines = content.splitlines()
    if len(lines) < 4 or lines[0].strip() != '---':
        raise HTTPException(status_code=400, detail='SKILL.md frontmatter is missing')
    try:
        end = next(index for index, line in enumerate(lines[1:], 1) if line.strip() == '---')
    except StopIteration as exc:
        raise HTTPException(status_code=400, detail='SKILL.md frontmatter is incomplete') from exc
    fields: dict[str, str] = {}
    for line in lines[1:end]:
        if ':' in line:
            key, value = line.split(':', 1)
            fields[key.strip()] = value.strip().strip('"\'')
    if fields.get('name') != skill_name or not fields.get('description'):
        raise HTTPException(status_code=400, detail='Skill name or description is invalid')
    for path in root.rglob('*.md'):
        text = path.read_text(encoding='utf-8')
        if SECRET_RE.search(text):
            raise HTTPException(status_code=400, detail=f'possible hard-coded secret in {path.relative_to(root).as_posix()}')
        parent = path.relative_to(root).parent
        for raw in MARKDOWN_LINK_RE.findall(text):
            target = raw.strip().split('#', 1)[0].strip()
            if not target or target.startswith(('http://', 'https://', 'mailto:', '#')):
                continue
            pure = PurePosixPath(parent, target)
            if pure.is_absolute() or '..' in pure.parts or '\\' in target:
                raise HTTPException(status_code=400, detail=f'unsafe reference in {path.relative_to(root).as_posix()}')
            candidate = (root / Path(*pure.parts)).resolve()
            try:
                candidate.relative_to(root)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail='reference escapes the Skill directory') from exc
            if not candidate.exists():
                raise HTTPException(status_code=400, detail=f'missing reference: {target}')


def _manifest_path(skill_name: str, version_id: str) -> Path:
    if not VERSION_RE.fullmatch(version_id):
        raise HTTPException(status_code=400, detail='invalid release version id')
    return RELEASES_ROOT / skill_name / 'versions' / version_id / 'manifest.json'


def _snapshot(skill_name: str, source: Path, actor: str, change_note: str) -> dict:
    sha256 = _tree_hash(source)
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    version_id = f'release-{stamp}-{sha256[:8]}'
    versions_root = RELEASES_ROOT / skill_name / 'versions'
    versions_root.mkdir(parents=True, exist_ok=True)
    destination = versions_root / version_id
    if destination.exists():
        version_id = f'{version_id}-{os.urandom(2).hex()}'
        destination = versions_root / version_id
    temporary = Path(tempfile.mkdtemp(prefix='.snapshot-', dir=versions_root))
    try:
        shutil.copytree(source, temporary / 'files', symlinks=False)
        manifest = {
            'version_id': version_id,
            'skill_name': skill_name,
            'sha256': sha256,
            'created_at': _now(),
            'created_by': actor,
            'change_note': change_note,
        }
        (temporary / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
        os.replace(temporary, destination)
        return manifest
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        raise


def _control_headers() -> dict[str, str]:
    return {'Authorization': f'Bearer {HERMES_CONTROL_TOKEN}'} if HERMES_CONTROL_TOKEN else {}


def _reload_and_health(skill_name: str) -> None:
    global _LAST_HEALTH_STATUS, _LAST_RELOAD_STATUS
    if not HERMES_RELOAD_URL or not HERMES_HEALTH_URL:
        if ALLOW_NOOP_RELOAD:
            _LAST_RELOAD_STATUS = 'noop_local_test'
            _LAST_HEALTH_STATUS = 'noop_local_test'
            return
        raise RuntimeError('Hermes reload and health URLs must both be configured')
    response = requests.post(
        HERMES_RELOAD_URL,
        json={'action': 'reload_skills', 'skills': [skill_name]},
        headers=_control_headers(),
        timeout=CONTROL_TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    _LAST_RELOAD_STATUS = 'ok'
    health = requests.get(HERMES_HEALTH_URL, headers=_control_headers(), timeout=CONTROL_TIMEOUT_SECONDS)
    health.raise_for_status()
    _LAST_HEALTH_STATUS = 'ok'


def _activate(skill_name: str, staged: Path, previous_sha256: str) -> dict:
    live = _skill_root(skill_name)
    candidate_sha256 = _tree_hash(staged)
    if candidate_sha256 == previous_sha256:
        raise HTTPException(status_code=409, detail='target version is already active')
    old = live.parent / f'.{skill_name}.previous-{os.urandom(6).hex()}'
    failed = live.parent / f'.{skill_name}.failed-{os.urandom(6).hex()}'
    os.replace(live, old)
    try:
        os.replace(staged, live)
        if _tree_hash(live) != candidate_sha256:
            raise RuntimeError('active Skill integrity check failed after activation')
        _reload_and_health(skill_name)
    except Exception as exc:
        if live.exists():
            os.replace(live, failed)
        os.replace(old, live)
        try:
            _reload_and_health(skill_name)
        except Exception:
            pass
        shutil.rmtree(failed, ignore_errors=True)
        raise HTTPException(status_code=502, detail=f'activation failed and previous Skill was restored: {exc}') from exc
    shutil.rmtree(old, ignore_errors=True)
    return {'sha256': candidate_sha256, 'reload_status': _LAST_RELOAD_STATUS, 'health_status': _LAST_HEALTH_STATUS}


def _assert_expected(live: Path, expected: str | None) -> str:
    current = _tree_hash(live)
    if expected and current != expected:
        raise HTTPException(status_code=409, detail='active Skill changed; reload the page before publishing')
    return current


def _active_editable_files(root: Path) -> list[dict[str, str]]:
    items = []
    for path in sorted(item for item in root.rglob('*.md') if item.is_file() and not item.is_symlink()):
        relative = path.relative_to(root).as_posix()
        if relative == 'SKILL.md' or (relative.startswith('references/') and '/' not in relative[len('references/'):]):
            content = path.read_text(encoding='utf-8')
            items.append({'path': relative, 'content': content, 'sha256': hashlib.sha256(content.encode('utf-8')).hexdigest()})
    return items


@app.get('/health')
def health() -> dict:
    return {'ok': True, 'skills_root_available': SKILLS_ROOT.is_dir(), 'reload_configured': bool(HERMES_RELOAD_URL and HERMES_HEALTH_URL)}


@app.get('/v1/skills/{skill_name}/status')
def status(skill_name: str, authorization: str | None = Header(default=None)) -> dict:
    _require_auth(authorization)
    live = _skill_root(skill_name)
    sha256 = _tree_hash(live)
    versions = _list_versions(skill_name, sha256)
    active = next((item for item in versions if item['active']), None)
    return {
        'skill_name': skill_name,
        'version_id': active['version_id'] if active else f'unmanaged-{sha256[:12]}',
        'sha256': sha256,
        'reload_status': _LAST_RELOAD_STATUS,
        'health_status': _LAST_HEALTH_STATUS,
    }


def _list_versions(skill_name: str, active_sha256: str) -> list[dict]:
    versions_root = RELEASES_ROOT / skill_name / 'versions'
    if not versions_root.is_dir():
        return []
    items = []
    for manifest_path in versions_root.glob('release-*/manifest.json'):
        try:
            value = json.loads(manifest_path.read_text(encoding='utf-8'))
            if value.get('version_id') != manifest_path.parent.name:
                continue
            value['active'] = value.get('sha256') == active_sha256
            items.append(value)
        except (OSError, ValueError):
            continue
    return sorted(items, key=lambda item: item['created_at'], reverse=True)


@app.get('/v1/skills/{skill_name}/versions')
def versions(skill_name: str, authorization: str | None = Header(default=None)) -> dict:
    _require_auth(authorization)
    live = _skill_root(skill_name)
    return {'items': _list_versions(skill_name, _tree_hash(live))}


@app.post('/v1/skills/{skill_name}/publish')
def publish(skill_name: str, payload: PublishRequest, authorization: str | None = Header(default=None)) -> dict:
    _require_auth(authorization)
    with _LOCK:
        live = _skill_root(skill_name)
        previous_sha256 = _assert_expected(live, payload.expected_active_sha256)
        _snapshot(skill_name, live, 'system', '发布前自动归档')
        staged = Path(tempfile.mkdtemp(prefix=f'.{skill_name}.stage-', dir=live.parent))
        shutil.rmtree(staged)
        try:
            shutil.copytree(live, staged, symlinks=False)
            seen: set[str] = set()
            for item in payload.files:
                relative = _safe_editable_path(item.path)
                if relative in seen:
                    raise HTTPException(status_code=400, detail='duplicate candidate file')
                seen.add(relative)
                if hashlib.sha256(item.content.encode('utf-8')).hexdigest() != item.sha256:
                    raise HTTPException(status_code=400, detail='candidate file sha256 mismatch')
                target = staged / Path(*PurePosixPath(relative).parts)
                if not target.is_file() or target.is_symlink():
                    raise HTTPException(status_code=400, detail='candidate may only replace an existing Markdown file')
                target.write_text(item.content, encoding='utf-8')
            _validate_candidate(skill_name, staged)
            candidate_sha256 = _tree_hash(staged)
            if candidate_sha256 == previous_sha256:
                raise HTTPException(status_code=409, detail='candidate is identical to the active Skill')
            version = _snapshot(skill_name, staged, payload.actor, payload.change_note)
            result = _activate(skill_name, staged, previous_sha256)
            staged = Path('')
            return {
                **result,
                'version_id': version['version_id'],
                'previous_sha256': previous_sha256,
                'operation_id': payload.operation_id,
                'active_files': _active_editable_files(_skill_root(skill_name)),
            }
        finally:
            if str(staged) and staged.exists() and staged != Path('.'):
                shutil.rmtree(staged, ignore_errors=True)


@app.post('/v1/skills/{skill_name}/rollback')
def rollback(skill_name: str, payload: RollbackRequest, authorization: str | None = Header(default=None)) -> dict:
    _require_auth(authorization)
    with _LOCK:
        live = _skill_root(skill_name)
        previous_sha256 = _assert_expected(live, payload.expected_active_sha256)
        manifest_path = _manifest_path(skill_name, payload.target_version_id)
        if not manifest_path.is_file() or manifest_path.is_symlink():
            raise HTTPException(status_code=404, detail='rollback version not found')
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        source = manifest_path.parent / 'files'
        if _tree_hash(source) != manifest.get('sha256'):
            raise HTTPException(status_code=409, detail='rollback snapshot integrity check failed')
        _validate_candidate(skill_name, source)
        _snapshot(skill_name, live, 'system', '回滚前自动归档')
        staged = Path(tempfile.mkdtemp(prefix=f'.{skill_name}.rollback-', dir=live.parent))
        shutil.rmtree(staged)
        try:
            shutil.copytree(source, staged, symlinks=False)
            version = _snapshot(skill_name, staged, payload.actor, payload.change_note)
            result = _activate(skill_name, staged, previous_sha256)
            staged = Path('')
            return {
                **result,
                'version_id': version['version_id'],
                'restored_from_version_id': payload.target_version_id,
                'previous_sha256': previous_sha256,
                'operation_id': payload.operation_id,
                'active_files': _active_editable_files(_skill_root(skill_name)),
            }
        finally:
            if str(staged) and staged.exists() and staged != Path('.'):
                shutil.rmtree(staged, ignore_errors=True)

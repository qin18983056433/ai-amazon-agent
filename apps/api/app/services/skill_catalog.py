from __future__ import annotations

import hashlib
import json
from pathlib import Path, PurePosixPath
from typing import Any

from app.core.config import get_settings


TEXT_EXTENSIONS = {'.md', '.yaml', '.yml', '.json', '.py', '.txt'}
MAX_VIEW_BYTES = 512 * 1024
EDITABLE_PATHS = {'SKILL.md'}

SKILL_CATALOG: dict[str, dict[str, Any]] = {
    'market-operations-research': {
        'display_name': '市场调研－运营',
        'module_key': 'operations',
        'description': '面向现有产品的运营市场调研，经过两次人工审核后输出可审计的数据汇总和中文运营报告。',
        'operating_principle': '先校验和清洗输入，再以 ASIN 与站点为唯一连接口径补齐证据；人工确认数据后才允许形成结论。',
        'workflow_steps': [
            '接收产品、目标站点与可选原始工作簿',
            '清洗数据并停在第一次人工审核',
            '补齐市场、销量、价格和属性证据',
            '生成数据汇总并停在第二次人工审核',
            '依据已审核工作簿生成 XLSX 与 Markdown 报告',
        ],
        'responsibilities': [
            '原始数据清洗、ASIN 去重和异常标记',
            '市场规模、趋势、竞争、品牌、价格和评价分析',
            '保持证据、缺失状态和人工审核过程可追溯',
            '生成运营数据汇总表和中文市场调研报告',
        ],
        'dependencies': [
            {'name': 'SellerSprite MCP', 'kind': 'MCP', 'role': '关键词、竞品与市场数据'},
            {'name': 'Xiyou MCP', 'kind': 'MCP', 'role': '类目与站点市场数据'},
            {'name': 'Keepa / Amazon Detail', 'kind': '数据工具', 'role': '历史和商品详情证据'},
            {'name': 'COS Artifact Service', 'kind': '存储服务', 'role': '审核文件与最终报告传输'},
        ],
    },
    'market-product-selection-research': {
        'display_name': '市场调研－选品',
        'module_key': 'product_selection',
        'description': '面向新品机会的分阶段市场调研，完整采集分页数据，经过清洗和两次人工审核后生成细分市场报告。',
        'operating_principle': '先完整、可续传地采集原始市场数据，再经过清洗、数据复核和细分规则确认；任何关键异常未核实时都不输出入场结论。',
        'workflow_steps': [
            '按关键词和站点完整采集 SellerSprite 分页数据',
            '导出原始工作簿，接收清洗关键词',
            '清洗并嵌入保留商品图片，停在第一次人工审核',
            '构建数据汇总，停在第二次人工审核',
            '确认细分规则并核验离群数据',
            '生成总体及细分市场 XLSX 与 ZIP 报告',
        ],
        'responsibilities': [
            '分页缓存、断点续传和数据完整性审计',
            '商品清洗、规格归一化和图片审核',
            '品牌、价格、Review、评分和新品表现分析',
            '细分市场划分、异常阻断和证据化准入判断',
        ],
        'dependencies': [
            {'name': 'SellerSprite MCP', 'kind': 'MCP', 'role': '关键词精准匹配与全量分页数据'},
            {'name': 'Xiyou MCP', 'kind': 'MCP', 'role': '类目、商品和站点补充数据'},
            {'name': '视觉识别服务', 'kind': 'AI 工具', 'role': '仅用于待人工复核的图片属性'},
            {'name': 'COS Artifact Service', 'kind': '存储服务', 'role': '原始、清洗、审核和最终文件传输'},
        ],
    },
}


def _catalog_root(root: Path | None = None) -> Path:
    configured_value = get_settings().skill_catalog_root.strip()
    configured = root or (Path(configured_value) if configured_value else Path(__file__).resolve().parents[4] / 'hermes-skills')
    return configured.expanduser().resolve()


def _skill_root(skill_name: str, root: Path | None = None) -> Path:
    if skill_name not in SKILL_CATALOG:
        raise KeyError('Skill not found')
    catalog_root = _catalog_root(root)
    candidate = (catalog_root / skill_name).resolve()
    if candidate.parent != catalog_root or not candidate.is_dir():
        raise FileNotFoundError('Skill content is unavailable')
    return candidate


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(65536), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _active_root(skill_name: str) -> Path | None:
    configured = str(getattr(get_settings(), 'skill_management_root', '') or '').strip() or './data/skill-management'
    root = Path(configured).expanduser().resolve() / skill_name / 'active'
    manifest_path = root / 'manifest.json'
    if not manifest_path.is_file() or manifest_path.is_symlink():
        return None
    try:
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return root if manifest.get('skill_name') == skill_name else None


def _effective_path(skill_name: str, relative: str, source_path: Path) -> Path:
    active = _active_root(skill_name)
    if active is not None:
        override = active / 'files' / Path(*PurePosixPath(relative).parts)
        if override.is_file() and not override.is_symlink():
            return override
    return source_path


def _category(relative_path: str) -> str:
    if relative_path == 'SKILL.md':
        return '主规则'
    prefix = relative_path.split('/', 1)[0]
    return {
        'references': '参考契约',
        'scripts': '校验与执行脚本',
        'agents': '展示配置',
        'assets': '模板资源',
    }.get(prefix, '其他')


def _language(path: Path) -> str:
    return {
        '.md': 'markdown',
        '.yaml': 'yaml',
        '.yml': 'yaml',
        '.json': 'json',
        '.py': 'python',
        '.txt': 'text',
    }.get(path.suffix.lower(), 'text')


def _files(skill_root: Path, skill_name: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for path in sorted(
        item for item in skill_root.rglob('*')
        if item.is_file()
        and not item.is_symlink()
        and '__pycache__' not in item.parts
        and item.suffix.lower() != '.pyc'
    ):
        try:
            path.resolve().relative_to(skill_root)
        except ValueError:
            continue
        relative = path.relative_to(skill_root).as_posix()
        effective = _effective_path(skill_name, relative, path)
        size = effective.stat().st_size
        items.append({
            'path': relative,
            'category': _category(relative),
            'size_bytes': size,
            'sha256': _file_sha256(effective),
            'viewable': path.suffix.lower() in TEXT_EXTENSIONS and size <= MAX_VIEW_BYTES,
            'editable': relative in EDITABLE_PATHS or (relative.startswith('references/') and path.suffix.lower() == '.md'),
        })
    return items


def _summary(skill_name: str, root: Path | None = None) -> dict[str, Any]:
    skill_root = _skill_root(skill_name, root)
    files = _files(skill_root, skill_name)
    tree_digest = hashlib.sha256()
    for item in files:
        tree_digest.update(item['path'].encode('utf-8'))
        tree_digest.update(item['sha256'].encode('ascii'))
    sha256 = tree_digest.hexdigest()
    active = _active_root(skill_name)
    active_manifest: dict[str, Any] = {}
    if active is not None:
        active_manifest = json.loads((active / 'manifest.json').read_text(encoding='utf-8'))
    return {
        'name': skill_name,
        **SKILL_CATALOG[skill_name],
        'version': str(active_manifest.get('version_id') or f'bundle-{sha256[:12]}'),
        'sha256': sha256,
        'file_count': len(files),
        'source_label': 'Hermes 已发布快照' if active_manifest else '项目随版本发布的 Skill 镜像（只读）',
        'runtime_status': '已记录最近一次原子发布结果' if active_manifest else '尚无本系统发布记录，展示项目基线镜像',
    }


def list_skill_summaries(root: Path | None = None) -> list[dict[str, Any]]:
    return [_summary(name, root) for name in SKILL_CATALOG]


def get_skill_detail(skill_name: str, root: Path | None = None) -> dict[str, Any]:
    skill_root = _skill_root(skill_name, root)
    return {**_summary(skill_name, root), 'files': _files(skill_root, skill_name)}


def get_skill_file(skill_name: str, file_path: str, root: Path | None = None) -> dict[str, Any]:
    skill_root = _skill_root(skill_name, root)
    normalized = file_path.replace('\\', '/')
    pure_path = PurePosixPath(normalized)
    if (
        not normalized
        or normalized.startswith('/')
        or '\\' in file_path
        or any(part in {'', '.', '..'} for part in pure_path.parts)
    ):
        raise ValueError('Invalid Skill file path')
    candidate = (skill_root / Path(*pure_path.parts)).resolve()
    try:
        candidate.relative_to(skill_root)
    except ValueError as exc:
        raise ValueError('Invalid Skill file path') from exc
    if not candidate.is_file():
        raise FileNotFoundError('Skill file not found')
    effective = _effective_path(skill_name, pure_path.as_posix(), candidate)
    size = effective.stat().st_size
    if effective.suffix.lower() not in TEXT_EXTENSIONS or size > MAX_VIEW_BYTES:
        raise ValueError('This Skill file is not available as text')
    return {
        'skill_name': skill_name,
        'path': pure_path.as_posix(),
        'category': _category(pure_path.as_posix()),
        'language': _language(candidate),
        'size_bytes': size,
        'sha256': _file_sha256(effective),
        'content': effective.read_text(encoding='utf-8'),
        'editable': pure_path.as_posix() in EDITABLE_PATHS or (
            pure_path.as_posix().startswith('references/') and candidate.suffix.lower() == '.md'
        ),
    }

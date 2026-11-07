from __future__ import annotations

import hashlib
import json
from pathlib import Path, PurePosixPath
from typing import Any

from app.core.config import get_settings


TEXT_EXTENSIONS = {'.md', '.yaml', '.yml', '.json', '.py', '.txt'}
MAX_VIEW_BYTES = 512 * 1024
EDITABLE_PATHS = {'SKILL.md'}
TRANSLATION_ROOT = Path(__file__).resolve().parents[1] / 'resources' / 'skill_translations'


def _main_rule_translation(skill_name: str, content: str, source_sha256: str) -> dict:
    """Reading aid only. Never publish translations or serve one for different rules.

    Bind the decoded source text, normalizing CRLF only, so a Git checkout's
    line-ending conversion does not invalidate an otherwise identical rule.
    The original byte hash is still returned for editing/version concurrency.
    """
    result = {'locale': 'zh-CN', 'status': 'unavailable', 'content': None,
              'source_sha256': source_sha256}
    try:
        manifest = json.loads((TRANSLATION_ROOT / 'manifest.json').read_text(encoding='utf-8'))
        expected = manifest.get(skill_name) if isinstance(manifest, dict) else None
        if not expected:
            return result
        actual = hashlib.sha256(content.replace('\r\n', '\n').encode('utf-8')).hexdigest()
        if actual != expected:
            return {**result, 'status': 'stale'}
        translated = (TRANSLATION_ROOT / f'{skill_name}.zh-CN.md').read_text(encoding='utf-8')
        if translated.strip() and len(translated.encode('utf-8')) <= MAX_VIEW_BYTES:
            return {**result, 'status': 'available', 'content': translated}
    except (OSError, ValueError, UnicodeError):
        # An optional reading aid must not break access to the executable original.
        pass
    return result

SKILL_CATALOG: dict[str, dict[str, Any]] = {
    'market-operations-research': {
        'display_name': '市场调研－运营',
        'module_key': 'operations',
        'path': 'hermes-skills/market-operations-research',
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
        'path': 'hermes-skills/market-product-selection-research',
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
    'review-intelligence': {
        'display_name': '评论分析－标签洞察',
        'module_key': 'review',
        'path': 'skills/review-intelligence',
        'description': '评论数据清洗、标签归一、产品竞品对比，生成痛点/爽点/痒点洞察报告。',
        'operating_principle': '先采集和清洗评论数据，再用本地模型进行标签分类和交叉验证，最后生成结构化 Excel 报表。',
        'workflow_steps': [
            '接收 ASIN 和评论数据',
            '清洗评论并归一化标签',
            '关联 Rufus/Alex 问答交叉验证',
            '产品与竞品对比分析',
            '生成痛点/爽点/痒点洞察 Excel 报告',
        ],
        'responsibilities': [
            '评论数据清洗与标签归一',
            '痛点/爽点/痒点分类',
            '产品竞品对比分析',
            '生成中文业务洞察报告',
        ],
        'dependencies': [
            {'name': 'Local Qwen', 'kind': 'AI 模型', 'role': '标签分类与翻译'},
            {'name': 'DeepSeek', 'kind': 'AI 模型', 'role': '复杂推理与总结'},
            {'name': 'SellerSprite MCP', 'kind': 'MCP', 'role': '评论数据采集'},
        ],
    },
    'amazon-alexa-qa': {
        'display_name': '评论分析－Alex问答采集',
        'module_key': 'review',
        'path': 'skills/amazon-alexa-qa',
        'description': '自动操作浏览器向 Amazon Rufus/Alex 提交问题并采集回答，用于评论交叉验证。',
        'operating_principle': '在真实浏览器会话中模拟用户提问，等待 SSE 流式回答完成后提取文本；单标签串行执行，多会话并行提高吞吐。',
        'workflow_steps': [
            '导航到 Amazon 首页或指定关键词搜索页',
            '打开 Alexa/Rufus 面板并确认输入就绪',
            '逐条注入问题并提交',
            '等待流式回答完成',
            '提取回答文本并回调后端',
        ],
        'responsibilities': [
            '浏览器自动化操作 Amazon Rufus 面板',
            '问题提交与回答等待',
            '回答文本提取与结构化输出',
            '失败重试与断点续传',
        ],
        'dependencies': [
            {'name': 'Hermes Gateway', 'kind': '智能体', 'role': '浏览器自动化执行'},
            {'name': 'Amazon Rufus/Alexa', 'kind': '外部服务', 'role': '问答生成'},
            {'name': 'Review Intelligence API', 'kind': '后端服务', 'role': '回调与结果存储'},
        ],
    },
}


def _catalog_root(root: Path | None = None) -> Path:
    configured_value = get_settings().skill_catalog_root.strip()
    configured = root or (Path(configured_value) if configured_value else Path(__file__).resolve().parents[4] / 'skills')
    return configured.expanduser().resolve()


def _skill_root(skill_name: str, root: Path | None = None) -> Path:
    if skill_name not in SKILL_CATALOG:
        raise KeyError('Skill not found')
    entry = SKILL_CATALOG[skill_name]
    # 支持自定义路径（比如 skills/amazon-alexa-qa），否则用默认 catalog_root/skill_name
    custom_path = entry.get('path')
    if custom_path:
        custom = Path(custom_path).expanduser()
        if not custom.is_absolute():
            catalog_root = _catalog_root(root)
            # Catalog paths are repository-relative (for example
            # ``hermes-skills/foo`` and ``skills/bar``), while production
            # config points SKILL_CATALOG_ROOT at ``/app/hermes-skills``.
            # Resolve from both the configured catalog root and its app root;
            # otherwise the former becomes ``/app/hermes-skills/hermes-skills``.
            candidates = [catalog_root / custom, catalog_root.parent / custom]
            if custom.parts and custom.parts[0].lower() in {'skills', 'hermes-skills'}:
                candidates.append(catalog_root / Path(*custom.parts[1:]))
            custom = next((candidate for candidate in candidates if candidate.is_dir()), candidates[0])
        candidate = custom.resolve()
        if not candidate.is_dir():
            raise FileNotFoundError(f'Skill content is unavailable: {candidate}')
        return candidate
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
    raw = effective.read_bytes()
    content = raw.decode('utf-8').replace('\r\n', '\n')
    sha256 = hashlib.sha256(raw).hexdigest()
    return {
        'skill_name': skill_name,
        'path': pure_path.as_posix(),
        'category': _category(pure_path.as_posix()),
        'language': _language(candidate),
        'size_bytes': size,
        'sha256': sha256,
        'content': content,
        'translation': _main_rule_translation(skill_name, content, sha256)
            if pure_path.as_posix() == 'SKILL.md' else None,
        'editable': pure_path.as_posix() in EDITABLE_PATHS or (
            pure_path.as_posix().startswith('references/') and candidate.suffix.lower() == '.md'
        ),
    }

from __future__ import annotations

import csv
import hashlib
import json
import re
from datetime import datetime, timezone
from io import BytesIO, StringIO
from pathlib import Path, PurePosixPath
from typing import Any
from uuid import uuid4
from zipfile import BadZipFile, ZipFile

from app.core.config import get_settings


MAX_FILE_SIZE = 20 * 1024 * 1024
MAX_FILES_PER_JOB = 5
ALLOWED_EXTENSIONS = {'.xlsx', '.csv'}
ALLOWED_ROLES = {'market_dataset', 'keyword_dataset', 'competitor_dataset', 'product_definition', 'reviewed_cleaned', 'reviewed_data_summary'}
DATA_SUMMARY_SHEETS = ['数据汇总', '品牌', '市场需求', '销售量', '平均单价']
DATA_SUMMARY_HEADER_PREFIXES = (
    # Product-selection V3 template.
    ['ASIN', '品牌', '颜色', '形状', '尺寸（inch，英寸）', '直径', '数量（pcs）'],
    # Keep accepting the current operations template until that workflow is upgraded.
    ['ASIN', '品牌', '颜色', '形状', '尺寸（ft）', '直径', '数量（pcs）'],
)
PENDING_REVIEW_LABELS = ('待人工审核', 'AI图片识别，待复核')
REPORT_SHEET_NAMES = {
    '说明与口径', '市场概览', '市场需求', 'ASIN明细', '月度趋势', '品牌分析', '价格分析', '属性分析', '评分评论', '数据质量',
    '00_结论总览', '01_数据质量', '02_品牌前列分析', '03_价格段分析', '04_Review段分析', '05_评分段分析',
    '06_新品分析', '07_清洗后明细', '08_图表数据', '09_结论审计', '10_字段与方法',
}


def _upload_root() -> Path:
    root = Path(get_settings().market_research_upload_dir).expanduser()
    if not root.is_absolute():
        root = Path.cwd() / root
    root.mkdir(parents=True, exist_ok=True)
    return root.resolve()


def _safe_filename(filename: str) -> str:
    basename = Path(filename.replace('\\', '/')).name
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', '-', basename).strip(' .-')
    return (cleaned[:120] or 'market-data.xlsx')


def _xlsx_sheet_names(archive: ZipFile) -> set[str]:
    import xml.etree.ElementTree as ET

    root = ET.fromstring(archive.read('xl/workbook.xml'))
    namespace = {'m': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
    return {node.attrib.get('name', '') for node in root.findall('.//m:sheet', namespace)}


def _validate_reviewed_data_summary(content: bytes) -> dict[str, Any]:
    from openpyxl import load_workbook

    workbook = load_workbook(BytesIO(content), read_only=True, data_only=False)
    try:
        if workbook.sheetnames != DATA_SUMMARY_SHEETS:
            raise ValueError(f'人工审核表必须且只能包含以下工作表并保持顺序：{"、".join(DATA_SUMMARY_SHEETS)}')
        worksheet = workbook['数据汇总']
        header_width = len(DATA_SUMMARY_HEADER_PREFIXES[0])
        headers = [str(worksheet.cell(1, index).value or '').strip() for index in range(1, header_width + 1)]
        if headers not in DATA_SUMMARY_HEADER_PREFIXES:
            raise ValueError('数据汇总表头不符合模板，禁止上传其他报表或原始数据')
        market_demand_headers = [
            str(workbook['市场需求'].cell(1, index).value or '').strip()
            for index in range(1, header_width + 1)
        ]
        if market_demand_headers != headers:
            raise ValueError('市场需求表头与数据汇总不一致，禁止上传其他报表或原始数据')
        asins: set[str] = set()
        data_rows = 0
        for row in worksheet.iter_rows(min_row=2):
            asin = str(row[0].value or '').strip().upper()
            if not asin:
                continue
            data_rows += 1
            if asin in asins:
                raise ValueError(f'数据汇总存在重复 ASIN：{asin}')
            asins.add(asin)
        pending_locations = [
            cell.coordinate
            for row in worksheet.iter_rows(min_row=2)
            for cell in row
            if any(label in str(cell.value or '') for label in PENDING_REVIEW_LABELS)
        ]
        pending_cells = len(pending_locations)
        if not data_rows:
            raise ValueError('数据汇总没有可用于生成报告的 ASIN 数据')
        return {
            'sheet_names': workbook.sheetnames,
            'data_rows': data_rows,
            'pending_review_cells': pending_cells,
            'pending_review_locations': pending_locations[:20],
        }
    finally:
        workbook.close()


def _validate_xlsx(content: bytes, role: str) -> dict[str, Any]:
    if not content.startswith(b'PK\x03\x04'):
        raise ValueError('文件扩展名为 .xlsx，但文件内容不是有效的 Excel 工作簿')
    try:
        with ZipFile(BytesIO(content)) as archive:
            names = set(archive.namelist())
            if 'xl/workbook.xml' not in names:
                raise ValueError('Excel 工作簿缺少 workbook.xml')
            if any(name.endswith('vbaProject.bin') for name in names):
                raise ValueError('不支持包含宏的 Excel 文件')
            if any(name.startswith('xl/externalLinks/') for name in names):
                raise ValueError('不支持包含外部链接的 Excel 文件')
            if role != 'reviewed_data_summary' and any(b'<f' in archive.read(name) for name in names if name.startswith('xl/worksheets/') and name.endswith('.xml')):
                raise ValueError('不支持包含公式的 Excel 文件，请先粘贴为值后上传')
            sheet_names = _xlsx_sheet_names(archive)
            if role != 'reviewed_data_summary' and len(sheet_names & REPORT_SHEET_NAMES) >= 3:
                raise ValueError('检测到这是已生成的市场调研报告，请上传卖家精灵/西柚导出的原始市场数据')
            if role == 'reviewed_data_summary':
                return _validate_reviewed_data_summary(content)
            return {'sheet_names': sorted(sheet_names)}
    except BadZipFile as exc:
        raise ValueError('Excel 文件已损坏或格式不正确') from exc


def _validate_csv(content: bytes) -> dict[str, Any]:
    if b'\x00' in content[:8192]:
        raise ValueError('CSV 文件包含二进制内容，无法读取')
    decoded = None
    encoding = ''
    for candidate in ('utf-8-sig', 'gb18030'):
        try:
            decoded = content.decode(candidate)
            encoding = candidate
            break
        except UnicodeDecodeError:
            continue
    if decoded is None:
        raise ValueError('CSV 编码无法识别，请保存为 UTF-8 后重新上传')
    rows = csv.reader(StringIO(decoded))
    header = next(rows, [])
    if not any(str(cell).strip() for cell in header):
        raise ValueError('CSV 文件没有有效表头')
    return {'encoding': encoding, 'columns': [str(cell).strip() for cell in header]}


def save_upload(user_id: int, filename: str, content_type: str, content: bytes, role: str) -> dict[str, Any]:
    if role not in ALLOWED_ROLES:
        raise ValueError('不支持的文件用途')
    if not content:
        raise ValueError('上传文件为空')
    if len(content) > MAX_FILE_SIZE:
        raise ValueError('单个文件不能超过 20MB')
    safe_name = _safe_filename(filename)
    extension = Path(safe_name).suffix.lower()
    if extension not in ALLOWED_EXTENSIONS:
        raise ValueError('仅支持 .xlsx 和 .csv 文件')
    if role in {'reviewed_cleaned', 'reviewed_data_summary'} and extension != '.xlsx':
        raise ValueError('人工审核后的表格必须上传 .xlsx 文件')
    inspection = _validate_xlsx(content, role) if extension == '.xlsx' else _validate_csv(content)

    file_id = f'mrf-{uuid4().hex}'
    directory = _upload_root() / str(user_id) / file_id
    directory.mkdir(parents=True, exist_ok=False)
    stored_path = directory / safe_name
    stored_path.write_bytes(content)
    metadata = {
        'file_id': file_id,
        'user_id': user_id,
        'original_name': safe_name,
        'stored_path': str(stored_path.resolve()),
        'content_type': content_type or ('text/csv' if extension == '.csv' else 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'),
        'size_bytes': len(content),
        'sha256': hashlib.sha256(content).hexdigest(),
        'role': role,
        'inspection': inspection,
        'created_at': datetime.now(timezone.utc).isoformat(),
    }
    (directory / 'metadata.json').write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding='utf-8')
    return metadata


def public_upload_metadata(metadata: dict[str, Any]) -> dict[str, Any]:
    return {key: metadata[key] for key in ('file_id', 'original_name', 'content_type', 'size_bytes', 'sha256', 'role', 'inspection')}


def _load_upload(user_id: int, file_id: str) -> dict[str, Any]:
    if not re.fullmatch(r'mrf-[0-9a-f]{32}', file_id):
        raise ValueError('上传文件标识无效')
    metadata_path = (_upload_root() / str(user_id) / file_id / 'metadata.json').resolve()
    if _upload_root() not in metadata_path.parents or not metadata_path.is_file():
        raise ValueError('上传文件不存在或已失效')
    metadata = json.loads(metadata_path.read_text(encoding='utf-8'))
    stored_path = Path(str(metadata.get('stored_path') or '')).resolve()
    if metadata.get('user_id') != user_id or metadata_path.parent not in stored_path.parents or not stored_path.is_file():
        raise ValueError('上传文件不存在或无权访问')
    content = stored_path.read_bytes()
    if len(content) != metadata.get('size_bytes') or hashlib.sha256(content).hexdigest() != metadata.get('sha256'):
        raise ValueError(f'上传文件校验失败：{metadata.get("original_name") or file_id}')
    return metadata


def _hermes_stored_path(local_path: Path) -> str:
    settings = get_settings()
    remote_root = settings.market_research_hermes_upload_dir.strip()
    if not remote_root:
        return str(local_path)
    relative = local_path.resolve().relative_to(_upload_root())
    return str(PurePosixPath(remote_root) / PurePosixPath(relative.as_posix()))


def resolve_job_uploads(user_id: int, references: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if len(references) > MAX_FILES_PER_JOB:
        raise ValueError('每个任务最多上传 5 个文件')
    resolved: list[dict[str, Any]] = []
    seen: set[str] = set()
    for reference in references:
        file_id = str(reference.get('file_id') or '')
        if file_id in seen:
            continue
        seen.add(file_id)
        metadata = _load_upload(user_id, file_id)
        role = str(reference.get('role') or metadata.get('role') or '')
        if role not in ALLOWED_ROLES:
            raise ValueError('不支持的文件用途')
        if role == 'reviewed_data_summary' and metadata.get('role') != 'reviewed_data_summary':
            raise ValueError('人工审核后的数据汇总必须以 reviewed_data_summary 用途重新上传并通过模板校验')
        if role == 'reviewed_cleaned' and metadata.get('role') != 'reviewed_cleaned':
            raise ValueError('人工审核后的清洗表必须以 reviewed_cleaned 用途重新上传')
        resolved.append({
            'file_id': file_id,
            'original_name': metadata['original_name'],
            'source_path': str(Path(metadata['stored_path']).resolve()),
            'stored_path': _hermes_stored_path(Path(metadata['stored_path'])),
            'content_type': metadata['content_type'],
            'size_bytes': metadata['size_bytes'],
            'sha256': metadata['sha256'],
            'role': role,
            'inspection': metadata.get('inspection') or {},
        })
    return resolved

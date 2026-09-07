from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter


HEADERS = [
    '序号', '图片', 'ASIN', 'SKU/规格', '品牌', '商品标题', '商品详情页链接', '商品主图URL',
    '父ASIN', '类目路径', '子类目及排名', '大类BSR', 'BSR增长数', 'BSR增长率(%)',
    '月销量', '月销量增长率(%)', '月销售额', '子体销量', '子体销售额', '变体数',
    '价格', 'Prime价格', '评分数', '月新增评分数', '留评率(%)', '评分', '毛利率(%)',
    'FBA费用', '上架日期', '配送方式', 'LQS', '卖家数', 'BuyBox卖家', '卖家国家/地区',
    '商品重量', '商品尺寸', '包装重量', '包装尺寸',
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description='Build a complete raw keyword-market workbook from cached SellerSprite pages (Fix2.2: manifest-verified).')
    parser.add_argument('--cache-dir', required=True,
                        help='parameter-hash cache namespace dir containing page-*.json and manifest.json')
    parser.add_argument('--output', required=True)
    parser.add_argument('--keyword', required=True)
    parser.add_argument('--marketplace', required=True)
    parser.add_argument('--month', required=True)
    return parser.parse_args()


def param_hash(params: dict) -> str:
    """与 collect_market_workbook.py 保持同一公式。"""
    import hashlib
    return hashlib.sha256(json.dumps(params, sort_keys=True).encode()).hexdigest()


def canonical_params(manifest: dict, args: argparse.Namespace) -> dict:
    """Fix2.2: 用固定正式参数重算 param_hash。returnFields/sort 取自 manifest 真实值。"""
    mp = manifest.get('params') or {}
    return {
        'tool': 'competitor_lookup',
        'keyword': args.keyword,
        'marketplace': args.marketplace,
        'month': args.month,
        'matchType': 3,
        'variation': 'Y',
        'size': 100,
        'returnFields': mp.get('returnFields'),
        'sort': mp.get('sort') or None,
    }


def page_fingerprint(items: list[Any]) -> str:
    import hashlib
    asins = [str(i.get('asin') or '').upper() for i in items]
    return hashlib.sha256((f'{len(asins)}|' + ','.join(asins)).encode()).hexdigest()


def load_manifest(cache_dir: Path) -> dict[str, Any]:
    mp = cache_dir / 'manifest.json'
    if not mp.exists():
        raise ValueError(f'manifest.json missing in {cache_dir}')
    try:
        return json.loads(mp.read_text(encoding='utf-8'))
    except Exception as e:
        raise ValueError(f'manifest.json unreadable: {e}')


def verify_manifest(cache_dir: Path, manifest: dict[str, Any], args: argparse.Namespace,
                    provider_pages: int, merged_unique: int, page1_total: Any) -> None:
    """构建前强制校验（Fix2.2 全量清单）；任一项不满足即抛错，不生成 raw.xlsx。"""
    problems: list[str] = []
    if manifest.get('status') != 'complete':
        problems.append(f"manifest.status must be 'complete'; got {manifest.get('status')}")
    # 1. 固定正式参数重算 param_hash
    params = manifest.get('params') or {}
    if params.get('keyword') != args.keyword:
        problems.append('manifest keyword mismatch')
    if params.get('marketplace') != args.marketplace:
        problems.append('manifest marketplace mismatch')
    if params.get('month') != args.month:
        problems.append('manifest month mismatch')
    if int(params.get('matchType') or -1) != 3:
        problems.append('manifest matchType must be 3')
    if params.get('variation') != 'Y':
        problems.append('manifest variation must be Y')
    if int(params.get('size') or 0) != 100:
        problems.append('manifest size must be 100')
    rf = params.get('returnFields')
    if not isinstance(rf, str) or rf in (None, 'see return_fields marker', '') or 'asin' not in rf:
        problems.append('manifest returnFields missing/unreal')
    if problems:
        raise ValueError('manifest validation failed: ' + '; '.join(problems))
    # 2. 重算 hash == 目录名 == manifest.param_hash
    canonical = canonical_params(manifest, args)
    calc_hash = param_hash(canonical)
    if calc_hash != cache_dir.name:
        problems.append(f'recomputed param_hash {calc_hash[:12]}… != cache dir name {cache_dir.name}')
    if calc_hash != manifest.get('param_hash'):
        problems.append(f'recomputed param_hash != manifest.param_hash')
    # 3. 状态一致性
    expected_pages = int(manifest.get('pages_total') or -1)
    if expected_pages != provider_pages:
        problems.append(f'manifest pages_total {expected_pages} != provider pages {provider_pages}')
    if manifest.get('successful_pages') != list(range(1, expected_pages + 1)):
        problems.append('manifest successful_pages != 1..provider_pages')
    for field in ('failed_pages', 'cancelled_pages', 'unrequested_pages'):
        if manifest.get(field):
            problems.append(f"manifest {field} not empty: {manifest.get(field)}")
    if manifest.get('snapshot_changed'):
        problems.append('manifest snapshot_changed must be false for build')
    # 4. 去重与 total 一致性
    if manifest.get('unique_asins') != merged_unique:
        problems.append(f"manifest unique_asins {manifest.get('unique_asins')} != merged {merged_unique}")
    if str(manifest.get('rows_total')) != str(page1_total):
        problems.append(f"manifest rows_total {manifest.get('rows_total')} != page-1 total {page1_total}")
    if problems:
        raise ValueError('manifest validation failed: ' + '; '.join(problems))


def load_and_validate_pages(cache_dir: Path) -> tuple[dict[int, dict[str, Any]], Any]:
    """读取缓存并执行完整性校验（Fix2.2）；任何一项不满足即抛错，绝不静默截断。
    返回 (pages, page1_total)。"""
    pages: dict[int, dict[str, Any]] = {}
    raw_bodies: dict[int, dict[str, Any]] = {}
    for path in sorted(cache_dir.glob('page-*.json')):
        if path.name == 'manifest.json':
            continue
        # 1. 文件名页码必须与响应页码一致
        try:
            filename_page = int(path.stem.rsplit('-', 1)[1])
        except (ValueError, IndexError):
            raise ValueError(f'cache filename not page-NNNN: {path.name}')
        try:
            body = json.loads(path.read_text(encoding='utf-8'))
        except Exception as e:
            raise ValueError(f'cache {path.name} corrupt: {e}')
        # Fix2.2: 每页 code == OK
        if body.get('code') != 'OK':
            raise ValueError(f'page {filename_page}: cached code != OK')
        data = response_data(body)
        raw_bodies[filename_page] = body
        resp_page = int(data.get('page') or 0)
        if resp_page != filename_page:
            raise ValueError(f'page/filename mismatch: {path.name} contains data.page={resp_page}')
        items = data.get('items')
        if not isinstance(items, list):
            raise ValueError(f'page {resp_page}: items not a list')
        # 2. 返回条数 1..100（契约 size=100，范围内不得为空）
        if not (1 <= len(items) <= 100):
            raise ValueError(f'page {resp_page}: {len(items)} items outside 1..100')
        pages[resp_page] = data
    if 1 not in pages:
        raise ValueError('page 1 cache is missing')
    # 3. 空页 / 越界页 / pages-total 一致性
    provider_pages = int(pages[1].get('pages') or 1)
    base_total = pages[1].get('total')
    for p, d in pages.items():
        if p > provider_pages:
            raise ValueError(f'cache contains pages beyond provider range {provider_pages}: {p}')
        if int(d.get('pages') or 0) != provider_pages:
            raise ValueError(f'page {p}: pages {d.get("pages")} != page-1 pages {provider_pages}')
        if str(d.get('total')) != str(base_total):
            raise ValueError(f'page {p}: total {d.get("total")} != page-1 total {base_total}')
    # 4. 页面指纹不得重复（整页内容重复 = 服务器兜底异常页）
    seen_fp: dict[str, int] = {}
    for p, d in pages.items():
        fp = page_fingerprint(d.get('items') or [])
        if fp in seen_fp and fp:
            raise ValueError(f'duplicate page fingerprint: page {p} identical to page {seen_fp[fp]}')
        seen_fp[fp] = p
    # 5. 1..provider_pages 必须全部连续存在
    missing = sorted(set(range(1, provider_pages + 1)) - pages.keys())
    if missing:
        raise ValueError(f'incomplete page cache, missing pages: {missing}')
    return pages, base_total


def response_data(payload: dict[str, Any]) -> dict[str, Any]:
    candidates = [payload, payload.get('response')]
    for candidate in candidates:
        if isinstance(candidate, dict) and isinstance(candidate.get('data'), dict):
            return candidate['data']
    content = payload.get('content')
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and isinstance(item.get('text'), str):
                try:
                    nested = json.loads(item['text'])
                except ValueError:
                    continue
                if isinstance(nested, dict) and isinstance(nested.get('data'), dict):
                    return nested['data']
    raise ValueError('cached page does not contain SellerSprite response.data')


def date_value(value: Any) -> str | None:
    if value in (None, ''):
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000, tz=timezone.utc).date().isoformat()
    return str(value)[:10]


def subcategories(value: Any) -> str | None:
    if not isinstance(value, list):
        return None
    return ' | '.join(f"{item.get('label', '')}({item.get('code', '')})#{item.get('rank', '')}" for item in value if isinstance(item, dict))


def row_values(item: dict[str, Any], index: int, marketplace: str) -> list[Any]:
    asin = str(item.get('asin') or '').strip().upper()
    domain = {'JP': 'co.jp', 'UK': 'co.uk'}.get(marketplace, 'com')
    return [
        index, None, asin, item.get('sku'), item.get('brand'), item.get('title'),
        f'https://www.amazon.{domain}/dp/{asin}' if asin else None, item.get('imageUrl'), item.get('parent'),
        item.get('nodeLabelPath'), subcategories(item.get('subcategories')), item.get('bsr'), item.get('bsrCv'),
        item.get('bsrCr'), item.get('units'), item.get('unitsGr'), item.get('revenue'), item.get('amzUnit'),
        item.get('amzSales'), item.get('variations'), item.get('price'), item.get('primePrice'), item.get('ratings'),
        item.get('ratingsCv'), item.get('ratingsRate'), item.get('rating'), item.get('profit'), item.get('fba'),
        date_value(item.get('availableDate')), item.get('fulfillment'), item.get('lqs'), item.get('sellers'),
        item.get('sellerName'), item.get('sellerNation'), item.get('weight'), item.get('dimension'),
        item.get('pkgWeight'), item.get('pkgDimensions'),
    ]


def main() -> int:
    args = parse_args()
    cache_dir = Path(args.cache_dir).resolve()
    manifest = load_manifest(cache_dir)
    pages, page1_total = load_and_validate_pages(cache_dir)
    provider_pages = int(pages[1].get('pages') or 1)
    expected_pages = provider_pages
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    duplicate_count = 0
    for page in range(1, expected_pages + 1):
        for item in pages[page].get('items') or []:
            if not isinstance(item, dict):
                continue
            asin = str(item.get('asin') or '').strip().upper()
            if not asin or asin in seen:
                duplicate_count += 1
                continue
            seen.add(asin)
            merged.append(item)
    # Fix2.2: 构建前强制校验采集状态（manifest/参数 hash/页一致性，否则不产出）
    verify_manifest(cache_dir, manifest, args, provider_pages, len(merged), page1_total)
    workbook = Workbook()
    info = workbook.active
    info.title = '查询信息'
    data = workbook.create_sheet('原始市场数据')
    navy = '17365D'
    light_blue = 'D9EAF7'
    white = 'FFFFFF'
    thin = Side(style='thin', color='D9E2F3')
    info.merge_cells('A1:D1')
    info['A1'] = f'卖家精灵 MCP 全量原始市场数据 — {args.keyword}'
    info['A1'].fill = PatternFill('solid', fgColor=navy)
    info['A1'].font = Font(color=white, bold=True, size=16)
    info['A1'].alignment = Alignment(vertical='center')
    info.row_dimensions[1].height = 30
    info.append([])
    info_rows = [
        ['项目', '值', '说明', '审计'],
        ['关键词', args.keyword, '原样传入 SellerSprite', '未人工改写'],
        ['Amazon站点', args.marketplace, '请求站点', f'marketplace={args.marketplace}'],
        ['数据月份', args.month, '请求月份', f'month={args.month}'],
        ['分页', expected_pages, '已获取全部工具报告分页', f'page 1..{expected_pages}'],
        ['MCP报告总数', pages[1].get('total'), '第1页响应的 total', '不等于去重数'],
        ['合并后唯一ASIN', len(merged), '按ASIN去重', f'重复/无ASIN行={duplicate_count}'],
        ['图片策略', '原始阶段仅保留URL', '清洗后才下载并嵌入保留商品图片', '避免无效下载'],
    ]
    for row in info_rows:
        info.append(row)
    for cell in info[3]:
        cell.fill = PatternFill('solid', fgColor=light_blue)
        cell.font = Font(color=navy, bold=True)
    for row in info.iter_rows(min_row=3, max_row=info.max_row, min_col=1, max_col=4):
        for cell in row:
            cell.border = Border(left=thin, right=thin, top=thin, bottom=thin)
            cell.alignment = Alignment(vertical='top', wrap_text=True)
    for col, width in {'A': 22, 'B': 30, 'C': 52, 'D': 32}.items():
        info.column_dimensions[col].width = width
    info.freeze_panes = 'A4'

    data.append(HEADERS)
    for index, item in enumerate(merged, start=1):
        data.append(row_values(item, index, args.marketplace))
    for cell in data[1]:
        cell.fill = PatternFill('solid', fgColor=navy)
        cell.font = Font(color=white, bold=True)
        cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        cell.border = Border(left=thin, right=thin, top=thin, bottom=thin)
    data.row_dimensions[1].height = 28
    data.freeze_panes = 'D2'
    data.auto_filter.ref = data.dimensions
    widths = {1: 8, 2: 12, 3: 15, 4: 28, 5: 18, 6: 70, 7: 38, 8: 38, 9: 15, 10: 42, 11: 34}
    for column in range(1, len(HEADERS) + 1):
        data.column_dimensions[get_column_letter(column)].width = widths.get(column, 16)
    for row in data.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(vertical='top', wrap_text=cell.column in {4, 6, 7, 8, 10, 11})
    for row in range(2, data.max_row + 1):
        for column in (7, 8):
            cell = data.cell(row, column)
            if cell.value:
                cell.hyperlink = str(cell.value)
                cell.style = 'Hyperlink'
    output = Path(args.output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(output)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

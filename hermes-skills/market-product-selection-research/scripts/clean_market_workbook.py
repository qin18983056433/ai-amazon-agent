from __future__ import annotations

import argparse
import math
import re
from pathlib import Path
from statistics import median
from typing import Any

from openpyxl import load_workbook


AUDIT_HEADERS = [
    'included_in_calculation', 'quality_issues', 'outlier_flag', 'estimated',
    'cleaning_keywords', 'source_row', '图片状态',
]
NUMERIC_FIELDS = ('价格', 'Prime价格', '月销量', '月销售额', '评分数', '评分')


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description='Clean a complete raw SellerSprite workbook before image downloads.')
    parser.add_argument('--input', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--keyword', action='append', required=True, dest='keywords')
    return parser.parse_args()


def text(value: Any) -> str:
    return str(value or '').strip()


def valid_asin(value: Any) -> bool:
    return bool(re.fullmatch(r'[A-Z0-9]{10}', text(value).upper()))


def title_matches(title: Any, keywords: list[str]) -> bool:
    normalized = re.sub(r'\s+', ' ', text(title).casefold())
    title_tokens = set(re.findall(r'[a-z0-9]+', normalized))
    for keyword in keywords:
        phrase = re.sub(r'\s+', ' ', keyword.casefold()).strip()
        keyword_tokens = re.findall(r'[a-z0-9]+', phrase)
        if keyword_tokens and all(token in title_tokens for token in keyword_tokens):
            return True
        if not keyword_tokens and phrase in normalized:
            return True
    return False


def numeric(value: Any) -> float | None:
    if value in (None, ''):
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        result = float(value)
    else:
        match = re.search(r'-?\d+(?:\.\d+)?', text(value).replace(',', ''))
        if not match:
            return None
        result = float(match.group())
    return result if math.isfinite(result) else None


def outlier_cutoff(values: list[float]) -> float | None:
    values = sorted(value for value in values if value >= 0)
    if len(values) < 8:
        return None
    midpoint = len(values) // 2
    lower = values[:midpoint]
    upper = values[midpoint + (len(values) % 2):]
    q1, q3 = median(lower), median(upper)
    return q3 + 3 * (q3 - q1)


def main() -> int:
    args = parse_args()
    keywords = list(dict.fromkeys(keyword.strip() for keyword in args.keywords if keyword.strip()))
    if not keywords:
        raise ValueError('at least one nonblank cleaning keyword is required')
    workbook = load_workbook(Path(args.input).resolve())
    if '原始市场数据' not in workbook.sheetnames:
        raise ValueError('raw workbook is missing 原始市场数据')
    sheet = workbook['原始市场数据']
    headers = [text(cell.value) for cell in sheet[1]]
    positions = {header: index + 1 for index, header in enumerate(headers) if header}
    for required in ('ASIN', '品牌', '商品标题'):
        if required not in positions:
            raise ValueError(f'raw workbook is missing {required}')

    records: list[dict[str, Any]] = []
    removals: list[list[Any]] = []
    seen: set[str] = set()
    for source_row in range(2, sheet.max_row + 1):
        values = [sheet.cell(source_row, column).value for column in range(1, sheet.max_column + 1)]
        asin = text(values[positions['ASIN'] - 1]).upper()
        reason = ''
        if not valid_asin(asin):
            reason = '非法或缺失ASIN'
        elif asin in seen:
            reason = 'ASIN重复'
        elif not title_matches(values[positions['商品标题'] - 1], keywords):
            reason = '标题不含清洗关键词'
        if reason:
            removals.append([source_row, asin, reason, text(values[positions['商品标题'] - 1])])
            continue
        seen.add(asin)
        values[positions['ASIN'] - 1] = asin
        if not text(values[positions['品牌'] - 1]):
            values[positions['品牌'] - 1] = 'Unknown'
        issues: list[str] = []
        for field in NUMERIC_FIELDS:
            column = positions.get(field)
            if not column:
                continue
            value = values[column - 1]
            parsed = numeric(value)
            if value not in (None, '') and (parsed is None or parsed < 0):
                values[column - 1] = None
                issues.append(f'{field}:非法值已剔除')
        records.append({'source_row': source_row, 'values': values, 'issues': issues})

    cutoffs: dict[str, float | None] = {}
    for field in ('价格', '月销量'):
        column = positions.get(field)
        candidates = [numeric(record['values'][column - 1]) for record in records] if column else []
        cutoffs[field] = outlier_cutoff([value for value in candidates if value is not None])

    sheet.title = '清洗结果'
    if sheet.max_row > 1:
        sheet.delete_rows(2, sheet.max_row - 1)
    for header in AUDIT_HEADERS:
        sheet.cell(1, sheet.max_column + 1, header)
    for record in records:
        flags: list[str] = []
        for field, cutoff in cutoffs.items():
            column = positions.get(field)
            value = numeric(record['values'][column - 1]) if column else None
            if cutoff is not None and value is not None and value > cutoff:
                flags.append(field)
        sheet.append(record['values'] + [
            True,
            '；'.join(record['issues']),
            '；'.join(flags),
            False,
            ' | '.join(keywords),
            record['source_row'],
            '待下载',
        ])
    sheet.freeze_panes = 'D2'
    sheet.auto_filter.ref = sheet.dimensions

    for name in ('清洗摘要', '清洗审计'):
        if name in workbook.sheetnames:
            del workbook[name]
    summary = workbook.create_sheet('清洗摘要', 0)
    summary.append(['指标', '数值'])
    summary.append(['输入数据行', max(0, len(records) + len(removals))])
    summary.append(['清洗后保留行', len(records)])
    summary.append(['删除行', len(removals)])
    summary.append(['清洗关键词', ' | '.join(keywords)])
    summary.append(['价格离群阈值', cutoffs['价格']])
    summary.append(['月销量离群阈值', cutoffs['月销量']])
    audit = workbook.create_sheet('清洗审计')
    audit.append(['原始行号', 'ASIN', '处理原因', '商品标题'])
    for removal in removals:
        audit.append(removal)

    output = Path(args.output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(output)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

#!/usr/bin/env python3
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from openpyxl import load_workbook


BASE_SHEETS = [
    '报告说明', '细分总览', '细分详细指标', '细分-季度趋势', '细分-品牌TOP3',
    '细分-品牌增长', '细分-产品结构', '未匹配规则明细', 'ASIN细分归属',
]
REBAR_SHEETS = [
    '01_J型12寸以内', '02_J型12至18寸', '03_J型18寸以上',
    '04_U型10寸以内', '05_U型10至16寸', '06_U型16寸以上',
    '07_I型12寸以内', '08_I型12至18寸', '09_I型18寸以上',
    '10_T型14寸以内', '11_T型14至17寸', '12_T型17寸以上', '13_q型所有规格',
]
REQUIRED_METRICS = ('同比销售额增幅', '同比价格增幅', '同比销量增幅', '我司市占率', '产品建议', '建议依据')


def as_number(value: object) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, str):
        cleaned = value.strip().replace(',', '').replace('$', '').replace('%', '')
        try:
            return float(cleaned)
        except ValueError:
            return None
    return None


def is_red_bold(cell: object) -> bool:
    font = getattr(cell, 'font', None)
    color = getattr(font, 'color', None)
    rgb_value = getattr(color, 'rgb', None)
    rgb = str(rgb_value)[-6:].upper() if getattr(color, 'type', None) == 'rgb' and rgb_value else ''
    return bool(getattr(font, 'bold', False) and rgb in {'FF0000', 'C00000', 'DC2626'})


def validate_workbook(path: Path, segment_sheets: list[str] | None = None) -> list[str]:
    errors: list[str] = []
    wb = load_workbook(path, data_only=False)
    configured_sheets = segment_sheets or REBAR_SHEETS
    expected = BASE_SHEETS + configured_sheets
    if wb.sheetnames != expected:
        errors.append('sheet order must exactly match the overall sheets followed by every configured submarket in rule order')
        return errors
    for ws in wb.worksheets:
        top_text = ' '.join(str(ws.cell(row, col).value or '') for row in range(1, min(ws.max_row, 8) + 1) for col in range(1, min(ws.max_column, 30) + 1))
        if ws.title != '报告说明' and '排序规则' not in top_text:
            errors.append(f'{ws.title}: missing visible sorting rule above the table header')
    for name in configured_sheets:
        ws = wb[name]
        text = ' '.join(str(cell.value or '') for row in ws.iter_rows(min_row=1, max_row=min(ws.max_row, 35)) for cell in row)
        for metric in REQUIRED_METRICS:
            if metric not in text:
                errors.append(f'{name}: missing {metric}')
        header_row = None
        for row in range(1, min(ws.max_row, 15) + 1):
            if any(str(ws.cell(row, col).value or '').strip().upper() == 'ASIN' for col in range(1, ws.max_column + 1)):
                header_row = row
                break
        if header_row is None:
            errors.append(f'{name}: missing top-20 ASIN table')
            continue
        headers = [str(ws.cell(header_row, col).value or '').strip() for col in range(1, ws.max_column + 1)]
        if not any('销售额' in value and '降序' in value for value in headers):
            errors.append(f'{name}: revenue header must state descending sort')
        asin_col = next(index + 1 for index, value in enumerate(headers) if value.upper() == 'ASIN')
        revenue_cols = [index + 1 for index, value in enumerate(headers) if '销售额' in value and '降序' in value]
        excellent_cols = [index + 1 for index, value in enumerate(headers) if value == '优秀标记']
        rows = []
        for row in range(header_row + 1, ws.max_row + 1):
            asin = str(ws.cell(row, asin_col).value or '').strip().upper()
            if re.fullmatch(r'[A-Z0-9]{10}', asin):
                rows.append(row)
        if len(rows) > 20:
            errors.append(f'{name}: top table contains {len(rows)} ASINs, expected at most 20')
        if revenue_cols:
            ordered = [(as_number(ws.cell(row, revenue_cols[0]).value), str(ws.cell(row, asin_col).value)) for row in rows]
            sortable = [(-1e100 if value is None else value, asin) for value, asin in ordered]
            if sortable != sorted(sortable, key=lambda item: (-item[0], item[1])):
                errors.append(f'{name}: top-20 rows are not revenue-descending then ASIN-ascending')
        if excellent_cols:
            for row in rows:
                is_excellent = str(ws.cell(row, excellent_cols[0]).value or '').strip() == '是'
                styled = any(is_red_bold(ws.cell(row, col)) for col in range(1, ws.max_column + 1))
                if is_excellent:
                    if not styled:
                        errors.append(f'{name}!{row}: excellent row is not red and bold')
                elif styled:
                    errors.append(f'{name}!{row}: non-excellent row must not contain red-and-bold reminder styling')
    return errors


def validate_zip(path: Path, segment_sheets: list[str] | None = None) -> list[str]:
    configured_sheets = segment_sheets or REBAR_SHEETS
    expected = ['00_总体市场报告.md'] + [f'{name}.md' for name in configured_sheets]
    try:
        with ZipFile(path) as archive:
            names = [name for name in archive.namelist() if not name.endswith('/')]
            if names != expected:
                return ['report.zip entries/order must be one overall report followed by every configured submarket report in rule order']
            for name in names:
                archive.read(name).decode('utf-8')
    except (BadZipFile, UnicodeDecodeError) as exc:
        return [f'invalid UTF-8 report ZIP: {exc}']
    return []


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('xlsx', type=Path)
    parser.add_argument('report_zip', type=Path)
    parser.add_argument(
        '--segment-sheet', action='append', default=[],
        help='Expected detail-sheet name in custom-rule order; repeat once per submarket. Omit for the built-in rebar rule.',
    )
    args = parser.parse_args()
    segment_sheets = args.segment_sheet or None
    errors = validate_workbook(args.xlsx, segment_sheets) + validate_zip(args.report_zip, segment_sheets)
    print({'valid': not errors, 'errors': errors})
    return 0 if not errors else 1


if __name__ == '__main__':
    raise SystemExit(main())

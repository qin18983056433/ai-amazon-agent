#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from openpyxl import load_workbook


SHEETS = ['数据汇总', '品牌', '市场需求', '销售量', '平均单价']
LEADING_HEADERS = ['ASIN', '品牌', '颜色', '形状', '尺寸（inch，英寸）', '直径', '数量（pcs）']
REVIEW_STATES = ('待人工审核', 'AI图片识别，待复核')
REMINDER_FILLS = {'FFFFF200', 'FFFFFF00', 'FFFFE699', 'FFF4B183', 'FFFFC000', 'FFFFD966'}


def fill_rgb(cell) -> str | None:
    color = cell.fill.fgColor
    return color.rgb.upper() if cell.fill.patternType == 'solid' and color.type == 'rgb' and color.rgb else None


def review_rule_coverage(sheet, last_row: int) -> tuple[set[str], int]:
    states: set[str] = set()
    covered_row = 0
    for conditional, rules in sheet.conditional_formatting._cf_rules.items():
        for cell_range in conditional.sqref.ranges:
            if cell_range.min_col <= 3 and cell_range.max_col >= 7:
                covered_row = max(covered_row, cell_range.max_row)
                for rule in rules:
                    text = ' '.join(str(value) for value in (list(getattr(rule, 'formula', []) or []) + [getattr(rule, 'text', '') or '']))
                    states.update(state for state in REVIEW_STATES if state in text)
    return states, covered_row


def validate(path: Path, final: bool) -> tuple[list[str], dict[str, int]]:
    formulas = load_workbook(path, data_only=False)
    values = load_workbook(path, data_only=True)
    errors: list[str] = []
    counts = {state: 0 for state in REVIEW_STATES}
    if formulas.sheetnames != SHEETS:
        errors.append(f'sheet order must be {SHEETS}')
        return errors, counts
    sheet = formulas['数据汇总']
    value_sheet = values['数据汇总']
    headers = [sheet.cell(1, column).value for column in range(1, 8)]
    if headers != LEADING_HEADERS:
        errors.append(f'数据汇总 leading headers must be {LEADING_HEADERS}')

    seen: set[str] = set()
    active_rows = 0
    for row in range(2, sheet.max_row + 1):
        asin = str(sheet.cell(row, 1).value or '').strip().upper()
        if not asin:
            continue
        active_rows += 1
        if asin in seen:
            errors.append(f'数据汇总!A{row}: duplicate ASIN {asin}')
        seen.add(asin)
        for column in range(1, sheet.max_column + 1):
            raw = sheet.cell(row, column).value
            displayed = value_sheet.cell(row, column).value
            if raw in (None, ''):
                errors.append(f'数据汇总!{sheet.cell(row, column).coordinate}: unexplained blank')
                continue
            for state in REVIEW_STATES:
                if state in str(raw) or state in str(displayed or ''):
                    counts[state] += 1
                    if final:
                        errors.append(f'数据汇总!{sheet.cell(row, column).coordinate}: unresolved {state}')
    if active_rows == 0:
        errors.append('数据汇总 contains no ASIN rows')

    last_active_row = max((row for row in range(2, sheet.max_row + 1) if sheet.cell(row, 1).value), default=1)
    for sheet_name in ('数据汇总', '市场需求'):
        styled_sheet = formulas[sheet_name]
        for row in range(2, last_active_row + 1):
            if not styled_sheet.cell(row, 1).value:
                continue
            for column in range(3, 8):
                cell = styled_sheet.cell(row, column)
                value = str(cell.value or '')
                if not any(state in value for state in REVIEW_STATES) and fill_rgb(cell) in REMINDER_FILLS:
                    errors.append(f'{sheet_name}!{cell.coordinate}: reminder fill on non-review value {value!r}')
        states, covered_row = review_rule_coverage(styled_sheet, last_active_row)
        if states != set(REVIEW_STATES) or covered_row < last_active_row:
            errors.append(
                f'{sheet_name}: review conditional formatting must cover both states through row {last_active_row}; '
                f'found states={sorted(states)}, covered_through={covered_row}'
            )
    return errors, counts


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('workbook', type=Path)
    parser.add_argument('--final', action='store_true')
    args = parser.parse_args()
    errors, counts = validate(args.workbook.resolve(), args.final)
    print(json.dumps({'valid': not errors, 'review_state_counts': counts, 'errors': errors}, ensure_ascii=False, indent=2))
    return 0 if not errors else 1


if __name__ == '__main__':
    raise SystemExit(main())

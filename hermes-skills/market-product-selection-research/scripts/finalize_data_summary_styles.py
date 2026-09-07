#!/usr/bin/env python3
from __future__ import annotations

import argparse
from copy import copy
from collections import OrderedDict
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import PatternFill
from openpyxl.utils import get_column_letter


TARGET_SHEETS = ('数据汇总', '市场需求')
REVIEW_STATES = ('待人工审核', 'AI图片识别，待复核')
WHITE = PatternFill('solid', fgColor='FFFFFFFF')
BLUE = PatternFill('solid', fgColor='FFC6EAF5')
REVIEW = PatternFill('solid', fgColor='FFFFF200')


def finalize(path: Path) -> None:
    workbook = load_workbook(path)
    for sheet_name in TARGET_SHEETS:
        sheet = workbook[sheet_name]
        last_row = max((row for row in range(2, sheet.max_row + 1) if sheet.cell(row, 1).value), default=1)
        if last_row < 2:
            continue

        # Clear stale template/reminder fills after all values are final. Preserve every
        # other style component and restore the workbook's alternating body banding.
        for row in range(2, last_row + 1):
            if not sheet.cell(row, 1).value:
                continue
            base_fill = BLUE if row % 2 == 0 else WHITE
            for column in range(3, 8):
                sheet.cell(row, column).fill = copy(base_fill)

        # Remove only obsolete review rules; preserve unrelated workbook rules.
        kept_rules = OrderedDict()
        for conditional, rules in sheet.conditional_formatting._cf_rules.items():
            filtered = []
            for rule in rules:
                rule_text = ' '.join(
                    str(value)
                    for value in (list(getattr(rule, 'formula', []) or []) + [getattr(rule, 'text', '') or ''])
                )
                if not any(state in rule_text for state in REVIEW_STATES):
                    filtered.append(rule)
            if filtered:
                kept_rules[conditional] = filtered
        sheet.conditional_formatting._cf_rules = kept_rules
        last_column = get_column_letter(sheet.max_column)
        target_range = f'A2:{last_column}{last_row}'
        for state in REVIEW_STATES:
            formula = f'ISNUMBER(SEARCH("{state}",A2))'
            sheet.conditional_formatting.add(target_range, FormulaRule(formula=[formula], fill=copy(REVIEW)))

    workbook.save(path)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('workbook', type=Path)
    args = parser.parse_args()
    finalize(args.workbook.resolve())
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

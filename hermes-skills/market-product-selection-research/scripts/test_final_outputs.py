#!/usr/bin/env python3
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from openpyxl import Workbook
from openpyxl.styles import Font

import validate_final_outputs as validator


class FinalOutputValidatorTests(unittest.TestCase):
    def build_workbook(self, path: Path, segment_sheets: list[str], *, ordinary_red_bold: bool = False) -> None:
        workbook = Workbook()
        workbook.remove(workbook.active)
        for name in validator.BASE_SHEETS + segment_sheets:
            sheet = workbook.create_sheet(name)
            if name == '报告说明':
                sheet['A1'] = '报告说明'
                continue
            sheet['A1'] = '排序规则：已验证当前期销售额降序，ASIN升序'
            if name not in segment_sheets:
                continue
            for column, metric in enumerate(validator.REQUIRED_METRICS, start=2):
                sheet.cell(2, column, metric)
            sheet.append([])
            sheet.append(['ASIN', '当前期销售额（降序）', '优秀标记'])
            sheet.append(['B012345678', 100, '是'])
            sheet['A5'].font = Font(color='FF0000', bold=True)
            sheet.append(['B012345679', 90, '否'])
            if ordinary_red_bold:
                sheet['A6'].font = Font(color='FF0000', bold=True)
        workbook.save(path)

    def build_zip(self, path: Path, segment_sheets: list[str]) -> None:
        with ZipFile(path, 'w') as archive:
            for name in ['00_总体市场报告.md'] + [f'{item}.md' for item in segment_sheets]:
                archive.writestr(name, '# 测试\n')

    def test_builtin_rebar_outputs_pass(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workbook = root / 'report.xlsx'
            report_zip = root / 'report.zip'
            self.build_workbook(workbook, validator.REBAR_SHEETS)
            self.build_zip(report_zip, validator.REBAR_SHEETS)
            self.assertEqual(validator.validate_workbook(workbook), [])
            self.assertEqual(validator.validate_zip(report_zip), [])

    def test_non_excellent_red_bold_row_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            workbook = Path(directory) / 'report.xlsx'
            self.build_workbook(workbook, validator.REBAR_SHEETS, ordinary_red_bold=True)
            errors = validator.validate_workbook(workbook)
            self.assertTrue(any('non-excellent row' in error for error in errors), errors)

    def test_custom_segment_count_and_order_pass(self) -> None:
        custom = ['01_自定义市场甲', '02_自定义市场乙']
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workbook = root / 'report.xlsx'
            report_zip = root / 'report.zip'
            self.build_workbook(workbook, custom)
            self.build_zip(report_zip, custom)
            self.assertEqual(validator.validate_workbook(workbook, custom), [])
            self.assertEqual(validator.validate_zip(report_zip, custom), [])


if __name__ == '__main__':
    unittest.main()

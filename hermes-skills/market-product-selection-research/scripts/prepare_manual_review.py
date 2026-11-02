"""Prepare an exact-keyword review workbook without cleaning; verify after embedding."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from openpyxl import load_workbook


def prepare(source: Path, output: Path) -> None:
    workbook = load_workbook(source)
    sheet = workbook['原始市场数据']
    sheet.title = '清洗结果'
    sheet.freeze_panes = 'D2'
    sheet.auto_filter.ref = sheet.dimensions
    output.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(output)


def verify(source: Path, output: Path) -> dict:
    raw = load_workbook(source)
    reviewed = load_workbook(output)
    before, after = raw['原始市场数据'], reviewed['清洗结果']
    headers = [cell.value for cell in before[1]]
    if [after.cell(1, col).value for col in range(1, len(headers) + 1)] != headers:
        raise ValueError('source headers changed')
    if before.max_row != after.max_row:
        raise ValueError('source row count changed')
    for row in range(2, before.max_row + 1):
        for col in range(1, len(headers) + 1):
            original, current = before.cell(row, col), after.cell(row, col)
            if original.value != current.value or original.data_type != current.data_type:
                raise ValueError(f'source value changed at {original.coordinate}')
    image_col = headers.index('图片')
    url_col = headers.index('商品主图URL') + 1
    final_headers = [cell.value for cell in after[1]]
    status_col = final_headers.index('图片状态') + 1
    anchors = []
    for image in after._images:
        anchor = image.anchor._from
        if anchor.col != image_col or not 1 <= anchor.row < after.max_row:
            raise ValueError('image anchor does not match a product row')
        anchors.append(anchor.row + 1)
    if len(set(anchors)) != len(anchors):
        raise ValueError('duplicate product image anchor')
    if after.max_row > 1 and not anchors:
        raise ValueError('no embedded images available for human review')
    failures = []
    for row in range(2, after.max_row + 1):
        if row in anchors:
            continue
        status = str(after.cell(row, status_col).value or '')
        url = after.cell(row, url_col).value
        if not ((url and status.startswith('下载失败：')) or (not url and status == '无图片URL')):
            raise ValueError(f'image missing without explicit failure at row {row}')
        failures.append({'row': row, 'reason': status})
    return {
        'automatic_cleaning_applied': False,
        'source_values_preserved': True,
        'asin_order_preserved': True,
        'images_verified': True,
        'source_rows': max(0, before.max_row - 1),
        'review_rows': max(0, after.max_row - 1),
        'embedded_images': len(anchors),
        'image_failures': failures,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--verify', action='store_true')
    args = parser.parse_args()
    if args.input.resolve() == args.output.resolve():
        raise ValueError('preserve the raw workbook; output must use a different path')
    if args.verify:
        print(json.dumps(verify(args.input, args.output), ensure_ascii=False, indent=2))
    else:
        prepare(args.input, args.output)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

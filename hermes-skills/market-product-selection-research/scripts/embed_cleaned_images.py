from __future__ import annotations

import argparse
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from io import BytesIO
from pathlib import Path
from urllib.request import Request, urlopen

from openpyxl import load_workbook
from openpyxl.drawing.image import Image as ExcelImage
from PIL import Image, ImageOps


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description='Download and embed retained product images into a cleaned workbook.')
    parser.add_argument('--input', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--cache-dir', required=True)
    parser.add_argument('--sheet')
    parser.add_argument('--concurrency', type=int, default=8)
    parser.add_argument('--timeout', type=int, default=20)
    return parser.parse_args()


def header_map(sheet) -> dict[str, int]:
    return {str(cell.value or '').strip(): cell.column for cell in sheet[1] if str(cell.value or '').strip()}


def cached_image(cache_dir: Path, asin: str, url: str, timeout: int) -> tuple[Path | None, str]:
    cache_dir.mkdir(parents=True, exist_ok=True)
    image_path = cache_dir / f'{asin}.jpg'
    meta_path = cache_dir / f'{asin}.json'
    url_hash = hashlib.sha256(url.encode('utf-8')).hexdigest()
    if image_path.is_file() and meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding='utf-8'))
            if meta.get('url_sha256') == url_hash and image_path.stat().st_size > 0:
                return image_path, '已缓存'
        except (OSError, ValueError):
            pass
    last_error = ''
    for _ in range(3):
        try:
            request = Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            with urlopen(request, timeout=timeout) as response:
                content_type = str(response.headers.get_content_type() or '')
                if not content_type.startswith('image/'):
                    raise ValueError(f'non-image response: {content_type}')
                content = response.read()
            with Image.open(BytesIO(content)) as source:
                normalized = ImageOps.exif_transpose(source).convert('RGB')
                normalized.thumbnail((96, 96))
                canvas = Image.new('RGB', (96, 96), 'white')
                canvas.paste(normalized, ((96 - normalized.width) // 2, (96 - normalized.height) // 2))
                canvas.save(image_path, 'JPEG', quality=82, optimize=True)
            meta_path.write_text(json.dumps({'source_url': url, 'url_sha256': url_hash}, ensure_ascii=False), encoding='utf-8')
            return image_path, '已下载并嵌入'
        except Exception as exc:  # preserve the final source failure for audit
            last_error = str(exc)
    return None, f'下载失败：{last_error[:180]}'


def main() -> int:
    args = parse_args()
    if not 1 <= args.concurrency <= 8:
        raise ValueError('concurrency must be between 1 and 8')
    source = Path(args.input).resolve()
    output = Path(args.output).resolve()
    cache_dir = Path(args.cache_dir).resolve()
    workbook = load_workbook(source)
    sheet_name = args.sheet or next((name for name in ('清洗结果', '原始市场数据') if name in workbook.sheetnames), None)
    if sheet_name is None or sheet_name not in workbook.sheetnames:
        raise ValueError(f'missing worksheet: {sheet_name or "清洗结果/原始市场数据"}')
    sheet = workbook[sheet_name]
    headers = header_map(sheet)
    required = {'图片', 'ASIN', '商品主图URL'}
    missing = required - headers.keys()
    if missing:
        raise ValueError(f'missing columns: {sorted(missing)}')
    status_col = headers.get('图片状态')
    if status_col is None:
        status_col = sheet.max_column + 1
        sheet.cell(1, status_col, '图片状态')
    sheet._images = []
    jobs: list[tuple[int, str, str]] = []
    for row in range(2, sheet.max_row + 1):
        asin = str(sheet.cell(row, headers['ASIN']).value or '').strip().upper()
        url = str(sheet.cell(row, headers['商品主图URL']).value or '').strip()
        if asin and url:
            jobs.append((row, asin, url))
        else:
            sheet.cell(row, status_col, '无图片URL')
    results: dict[int, tuple[Path | None, str]] = {}
    with ThreadPoolExecutor(max_workers=args.concurrency, thread_name_prefix='product-image') as executor:
        futures = {executor.submit(cached_image, cache_dir, asin, url, args.timeout): row for row, asin, url in jobs}
        for future in as_completed(futures):
            results[futures[future]] = future.result()
    image_col_letter = sheet.cell(1, headers['图片']).column_letter
    for row, _, _ in jobs:
        image_path, status = results[row]
        sheet.cell(row, status_col, status)
        sheet.row_dimensions[row].height = max(sheet.row_dimensions[row].height or 15, 64)
        if image_path:
            image = ExcelImage(image_path)
            image.width = 58
            image.height = 58
            sheet.add_image(image, f'{image_col_letter}{row}')
    sheet.column_dimensions[image_col_letter].width = max(sheet.column_dimensions[image_col_letter].width or 0, 12)
    output.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(output)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

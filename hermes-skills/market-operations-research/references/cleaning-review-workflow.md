# Cleaning and review workflow

## Cleaning rules

1. Work from an immutable copy of the uploaded workbook.
2. Preserve sheet structure and all embedded images. The original B-column image cells and images must remain in the cleaned workbook.
3. Normalize ASIN to uppercase and remove duplicate ASIN rows. Keep the first complete row and audit all merged/removed rows.
4. Normalize blank brand to `Unknown`.
5. Remove structurally invalid values/rows only when the invalidity is provable; record row number, ASIN, field, original value, and reason.
6. Mark extreme price or extreme sales with `outlier_flag`; do not delete automatically.
7. Apply each user-supplied cleaning keyword against the product title using case-insensitive token/phrase matching. Delete rows that do not contain a required product keyword.
8. Apply explicit false-positive exclusions. For example, when the requested product keyword is `stakes`, a title whose only apparent match is `staples` is irrelevant. Do not invent product-specific exclusions not supplied or supported by the current sample.
9. Preserve a complete `removed_rows` audit with original row number, ASIN, title, and reason.

## Required pause

After exporting the cleaned workbook, stop. Do not call sales, Keepa, Amazon detail, OCR, or report-generation tools.

The response must contain both messages:

1. `人工审核标准：根据图片列的内容判断是否是同类产品，相同类做保留，不相关就删除。`
2. `请审核当前已清洗完成的表格，审核通过没有修改请回复：继续执行。如果需要修改请直接上传修改后的文件回复：已修改，继续执行`

Resume only when the backend sends `action: research_after_review` and `review_approved: true`. A revised user-uploaded workbook takes priority over the prior cleaned artifact.

This approval unlocks data collection, not automatic report generation. After the data summary is populated, apply the second review gate from the data-summary contract. Report generation resumes only with `action: report_after_data_review`, exactly one `reviewed_data_summary` upload, and `data_review_approved: true`.

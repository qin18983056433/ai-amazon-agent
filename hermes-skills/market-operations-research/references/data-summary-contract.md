# Approved data-summary contract

## Template lock

Use `assets/golden/运营数据汇总模板.xlsx` as the golden workbook. Copy it for every task, clear all example body values, and populate only current-task data. Preserve these sheets and order exactly: `数据汇总`, `品牌`, `市场需求`, `销售量`, `平均单价`.

Preserve headers, fills, borders, fonts, widths, row patterns, currency/count formats, frozen panes, and the `平均单价` total-average formulas. Extend the existing body-row style if the approved ASIN count differs. Never carry golden sample values into a new task.

The `市场需求` sheet must begin with these exact columns before monthly revenue columns: `ASIN`, `品牌`, `颜色`, `形状`, `尺寸（ft）`, `直径`, `数量（pcs）`. Monthly revenue starts immediately after `数量（pcs）`.

## Periods

- Monthly sales/revenue: January of the previous calendar year through the month immediately before `period_end/current date`.
- Quarterly average price: all four quarters of the previous year through the current quarter.
- Label the current incomplete quarter explicitly, such as `2026Q3（未完整，截至2026/7）`.
- A listing-quarter average uses only actual listed months and must be labeled `部分季度（上架后月份）` in audit metadata.
- Compute quarterly average price only from actual monthly/daily price records. Do not average status text or invent missing months.

## Source priority

Write ASIN, brand, and other directly available cleaned fields without re-querying.

For monthly sales: preserve valid existing values; then query SellerSprite competitor lookup by exact marketplace, ASIN, and month; fill only real exact returns; record tool parameters and cache metadata. If the product was listed but all approved sources return no value, use `数据源无记录`.

For quarterly prices: preserve valid actual history; then use Keepa actual daily/monthly price history for the exact ASIN/site; exclude unavailable or negative sentinel observations; calculate each quarter only from returned observations and record coverage months.

For color, shape, dimensions, diameter, and quantity, stop at the first explicit proof in this order: cleaned/raw SKU and detailed-parameter/title/bullet fields; Amazon structured detail parameters; Amazon bullets; exact-ASIN detail MCP result; product images through the configured vision helper.

Do not infer specifications from generic knowledge. For vision, send the local image path or URL to `custom:ephone / gpt-5.4-nano`, for example: `看一下 <image-path-or-url>，只转录图片中明确可见的规格文字；不要猜测。` If only the image explicitly supports a value, write the value together with `AI图片识别，待复核` and retain the evidence reference. If an image merely looks compatible but has no explicit proof, use `待人工审核`; never leave a current-task data cell silently blank.

## Status vocabulary

- `未上架`: an exact listing/available date proves the ASIN had not launched for the entire cell period.
- `数据源无记录`: the ASIN was listed, but approved sources returned no value.
- `待人工审核`: evidence exists but is genuinely ambiguous or conflicting.
- `AI图片识别，待复核`: only the vision helper found explicit image evidence.

Use the approved status fills from the golden workbook. Do not replace missing values with zero, averages, estimates, forecasts, or guesses.

## Missing-cell rule

For every current-task ASIN row, define the expected attribute, monthly, and quarterly cells before population. Every expected cell must contain either an authentic value or exactly one approved status. Blank cells are allowed only in unused template rows outside the current-task ASIN range.

The final response must include `status_cell_audit` with this shape:

```json
{
  "expected_cells": 44,
  "real_value_cells": 23,
  "blank_cells": 0,
  "status_counts": {
    "未上架": 8,
    "数据源无记录": 9,
    "待人工审核": 2,
    "AI图片识别，待复核": 2
  }
}
```

`expected_cells` must equal `real_value_cells` plus all four status counts. `blank_cells` must be zero. Copy the same four counts to `summary.status_cell_counts` so the response validator can reconcile the workbook audit and summary.

## Mandatory data-review gate

When either `待人工审核` or `AI图片识别，待复核` is non-zero, export the workbook as `review_xlsx`, return `status: awaiting_review` and `stage: data_review`, and stop. Do not write or upload the Markdown report and do not emit market conclusions or recommendations.

The user must edit and upload that workbook with role `reviewed_data_summary`. Only `action: report_after_data_review` with `data_review_approved: true` may generate the final report. Use the uploaded workbook as the sole authoritative metric input; do not refresh or overwrite its values. Final output requires both human-review status counts to be zero.

## Validation

- Verify the five sheet names/order and exact headers.
- Verify every ASIN is unique.
- Verify status counts reconcile with audit JSON.
- Verify every expected current-task cell is populated and `blank_cells` is zero.
- Verify `未上架` cells are supported by exact dates.
- Verify no formula errors and all five sheets render legibly.
- Verify the final report contains no generic Enter/Cautious/Avoid market-entry score. Product-line gap suggestions must be conditional on current segment evidence and verification steps.

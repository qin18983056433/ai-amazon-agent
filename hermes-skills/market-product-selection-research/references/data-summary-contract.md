# Selection data-summary contract

## Template lock

Copy `assets/golden/选品数据汇总模板.xlsx`. Preserve sheet order exactly: `数据汇总`, `品牌`, `市场需求`, `销售量`, `平均单价`. Preserve the leading identity/attribute headers, styles, widths, number formats, tables, frozen panes, and summary-formula pattern. Replace the time-period headers with the required current task window, extending or reducing period columns while copying the adjacent style and formula pattern. Extend the last body-row pattern when more than 84 ASINs exist; never truncate ASINs to template capacity.

Before use, verify the template SHA-256 and structural metadata against `assets/golden/template-manifest.json`. Stop if either differs.

The leading columns of both `数据汇总` and `市场需求` are: `ASIN`, `品牌`, `颜色`, `形状`, `尺寸（inch，英寸）`, `直径`, `数量（pcs）`.

## Authority and periods

- Row membership comes only from the user-reviewed cleaned workbook.
- Monthly sales: January of the previous calendar year through the month before the current/request period.
- Quarterly average prices: all four quarters of the previous year through the current quarter; label an incomplete current quarter with its actual cutoff month.
- Use actual source records only. Do not fabricate, forecast, backfill with averages, or interpret missing values as zero.

## Source order

- Reuse valid reviewed/raw fields first.
- Monthly sales: exact-ASIN and exact-month SellerSprite result.
- Quarterly price: exact-ASIN Keepa history; exclude unavailable and negative sentinels, then calculate from actual observations.
- Attributes: SKU/detailed parameters/title/bullets; Amazon structured details; Amazon bullets; exact-ASIN detail MCP; finally image transcription through `custom:ephone / gpt-5.4-nano`.
- Image-only evidence must include `AI图片识别，待复核`; ambiguity or conflict uses `待人工审核`.

## Specification normalization

- Store product length in inches under `尺寸（inch，英寸）`.
- Convert `1 inch = 25.4 mm`.
- Normalize diameter to common inch fractions when the metric value is materially equivalent: `8 mm → 5/16"`; `12 mm → 1/2"`. Preserve the original evidence in the audit.
- Apply the major-market-class principle only after multi-source verification. Example: a structured dimension of `13.78` conflicts with a title explicitly stating `12 Inch`; verify other fields/sources and classify as `12` only when the evidence supports that market class. Never normalize an outlier from one field alone.
- Record original value, normalized value, sources checked, and resolution reason. Conflicts that remain unresolved stay `待人工审核`.

## Status vocabulary

Only these missing/review states are allowed: `未上架`, `数据源无记录`, `待人工审核`, `AI图片识别，待复核`. Do not leave silent blanks in required cells. `未上架` requires an exact available date proving the item was unavailable for the whole period.

The `data_review` workbook may contain the two review states. The accepted final workbook must contain zero `待人工审核` and zero `AI图片识别，待复核` cells.

## Review-highlight invariant

Review highlighting is derived from the final cell text, never from an earlier missing-data state. Finish all data writes first, then run `scripts/finalize_data_summary_styles.py`.

- In `数据汇总` and `市场需求`, only cells whose final text contains `待人工审核` or `AI图片识别，待复核` may display the bright-yellow review reminder.
- Replacing a review state with a confirmed value must remove the reminder automatically. Do not leave a static yellow fill behind.
- Normal values in the attribute columns `颜色` through `数量（pcs）` use only the existing blue/white row banding. The template's legacy amber/orange body fills are not semantic and must not be copied into the output.
- Conditional-format ranges must extend through the actual last ASIN row, including rows added beyond the template's original capacity, and must cover both review states.
- `scripts/validate_data_summary.py` is the release gate; any non-review cell carrying a review/legacy reminder fill, or any incomplete review-rule range, makes the workbook invalid.

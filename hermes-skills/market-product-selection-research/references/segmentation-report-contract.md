# Selection segmentation and report contract

## Rules

Accept either a named built-in rule or a custom rule. For custom rules require: rule name, dimensions, every interval/category, and unmatched-item handling. Never invent omitted boundaries.

### 钢筋钉细分规则

Create these 13 named submarkets:

- `J型 12寸以内`, `J型 12寸-18寸`, `J型 18寸以上`
- `U型 10寸以内`, `U型 10寸-16寸`, `U型 16寸以上`
- `I型 12寸以内`, `I型 12寸-18寸`, `I型 18寸以上`
- `T型 14寸以内`, `T型 14寸-17寸`, `T型 17寸以上`
- `q型所有规格`

This list is also the mandatory output order in XLSX and Markdown. Boundaries are disjoint: the first interval includes its upper bound; the middle interval is greater than the first bound and less than the last bound; the last interval includes its lower bound. Thus J=12 belongs to the first group and J=18 to the last group. Only undefined shapes or unresolved dimensions enter `未匹配规则／待人工确认`; numeric gaps inside J/U/I/T are forbidden.

## Outlier and evidence gate

Flag a metric before report generation when any condition holds: absolute revenue or unit growth is at least 100%; absolute price growth is at least 30%; the prior-period revenue is below USD 5,000; fewer than 10 comparable ASINs support the metric; missing-source cells occur in either period; listing-date sources conflict; or the value is outside Q1−3×IQR/Q3+3×IQR among comparable segment metrics.

For every flag:

1. Recalculate from row-level accepted cells and record numerator, denominator, ASIN set, periods and formula.
2. Separate `全量市场同比` from `同ASIN可比同比` and disclose new-listing contribution. Never describe a cohort-mix increase as mature-product growth.
3. Prefer monthly source `totalAmount` for revenue. Do not present `销量 × 季度均价` as observed revenue; if it is the only possible calculation, label it `测算销售额` and do not use it alone for a product recommendation.
4. Cross-check material contributors with SellerSprite sales history/competitor data and listing date, then Keepa price history when price drives the flag. Cache raw responses. A source timestamp, tool, ASIN/month coverage, returned values and conflict result are mandatory evidence.
5. Treat `数据源无记录` as unknown. Exclude it from both numerator and denominator and report coverage. Treat `未上架` as zero only with verified date evidence.
6. If the second source agrees within 10% for units/revenue and listing status is consistent, mark `已验证` and show its source/evidence beside the outlier. If it disagrees by more than 10%, the date conflicts, or the historical source is unavailable, mark `未验证` and stop at `outlier_review`; do not emit final conclusions.

Quarterly YoY must compare matching complete months only. An incomplete current quarter must compare the same number of months from the prior-year quarter and be visibly marked `未完整`. Low-base and fewer-than-10-comparable-ASIN metrics cannot enter fastest-growth rankings.

## Required analysis within each submarket

- Total sales and revenue share, SKU count, average price, and new-product share for listings no older than one year.
- Combined company share for `MYSIT`, `AAGUT`, `OK5STAR`, `VVOKGO`, `EUOKOK`; for rebar stakes exclude MYSIT.
- Revenue TOP3 brands with share and average price.
- 2026 Q1/Q2/Q3/Q4 revenue and unit growth versus the matching 2025 quarters. Mark future or incomplete quarters instead of extrapolating.
- The two fastest-growing brands supported by comparable periods; describe their product structure and price characteristics.
- Analyze color, diameter, pack quantity, and other product structure inside submarkets only, not as top-level market splits.
- Identify opportunities supported by six-month and twelve-month growth, high realized price, company underrepresentation, and profit potential.

## Profit language

Do not present profit margin as fact without actual landed cost, fees, and selling price. If required inputs exist, show the auditable formula. Otherwise label the result `利润潜力估计` or `成本数据不足，待测算`, list assumptions, and never use it as the sole recommendation basis.

## Report opening and conclusion

Open with the largest submarkets, company share in each, material gaps, and prominent warnings. Then provide evidence-backed recommendations on shape, length, diameter, pack count, and surface treatment. Explain whether the choice targets margin, growth, underserved demand, or differentiated competition. Do not output a generic Enter/Cautious/Avoid score.

All metrics must trace to cells in the accepted reviewed workbook. Verification queries supplement evidence only and never silently overwrite human-reviewed values.

## Output order, sorting and package

The workbook keeps these overall sheets first: `报告说明`, `细分总览`, `细分详细指标`, `细分-季度趋势`, `细分-品牌TOP3`, `细分-品牌增长`, `细分-产品结构`, `未匹配规则明细`, `ASIN细分归属`. Append exactly these sheets in order for the built-in rebar rule:

`01_J型12寸以内`, `02_J型12至18寸`, `03_J型18寸以上`, `04_U型10寸以内`, `05_U型10至16寸`, `06_U型16寸以上`, `07_I型12寸以内`, `08_I型12至18寸`, `09_I型18寸以上`, `10_T型14寸以内`, `11_T型14至17寸`, `12_T型17寸以上`, `13_q型所有规格`.

Each segment sheet contains the top 20 source rows, quarterly revenue/unit/price growth, company share, recommendation and evidence. Sort the top-20 table by verified current-period revenue descending, then ASIN ascending. Every table must state its sort rule immediately above its header and mark the primary sorted header with `（降序）` or `（升序）`. Never rely on physical row order without the note.

Mark a row red and bold only when `优秀标记=是`. The deterministic rule is: current-period verified revenue is in the segment top 5, or verified YoY revenue growth is at least 30% and current revenue is at least the segment median. Low-base, unverified or missing-coverage rows can never be excellent. State this rule in the sheet.

The second final artifact is `report.zip`, containing UTF-8 Markdown files in the same order: `00_总体市场报告.md` and `01_...md` through `13_...md`. For custom rules, create exactly one detail sheet and one Markdown file per user-defined submarket, in the user-provided order.

# Raw and cleaned workbook contract

## Raw workbook

The raw workbook contains `查询信息` and `原始市场数据`. It contains every unique ASIN returned by all completed pages and retains the complete row order after ASIN deduplication.

Keep these 38 columns in this order:

`序号`, `图片`, `ASIN`, `SKU/规格`, `品牌`, `商品标题`, `商品详情页链接`, `商品主图URL`, `父ASIN`, `类目路径`, `子类目及排名`, `大类BSR`, `BSR增长数`, `BSR增长率(%)`, `月销量`, `月销量增长率(%)`, `月销售额`, `子体销量`, `子体销售额`, `变体数`, `价格`, `Prime价格`, `评分数`, `月新增评分数`, `留评率(%)`, `评分`, `毛利率(%)`, `FBA费用`, `上架日期`, `配送方式`, `LQS`, `卖家数`, `BuyBox卖家`, `卖家国家/地区`, `商品重量`, `商品尺寸`, `包装重量`, `包装尺寸`.

The raw workbook keeps column B empty and does not contain drawing objects. `商品主图URL` remains the source for the cleaning stage.

“Complete data” means all unique product rows returned across every provider page, not all response fields. Do not impose a row-count cap and do not append arbitrary MCP fields beyond this template.

## Cleaned workbook

Exact-keyword exception: prepare this workbook from the complete raw file with `prepare_manual_review.py`, then embed images. Preserve all original source columns, values and ASIN order; do not run automatic cleaning or require cleaning keywords. The sheet is named `清洗结果` for compatibility with the human-reviewed upload. Only image status metadata is appended. Verify against the original raw file after embedding. Image failures remain explicit and never remove rows. Broad-keyword cleaning continues to follow the rules below.

- Preserve the same 38 source columns and append audit fields rather than deleting source evidence.
- Column B contains one image anchored to the matching product row when download succeeds.
- Keep `商品主图URL` even after embedding.
- Append `included_in_calculation`, `quality_issues`, `outlier_flag`, `estimated`, `cleaning_keywords`, `source_row`, and `图片状态`.
- Freeze the header row and the first three columns. Make image rows at least 60 points high.
- Include `清洗摘要` and `清洗审计` sheets.

## Validation

- Raw exported row count equals the manifest unique-ASIN count.
- Cleaned exported row count equals retained rows in the cleaning audit.
- Embedded drawing count plus image-failure count equals cleaned row count with a nonblank image URL.
- No formula errors and no unexplained blank ASIN cells.

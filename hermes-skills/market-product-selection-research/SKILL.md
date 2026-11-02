---
name: market-product-selection-research
description: "Run the staged Amazon new-product selection workflow: collect every SellerSprite keyword result page, export raw data, clean and embed retained images, build an auditable data-summary workbook, pause for two human reviews and segmentation rules, then produce a segment-level selection report. Never use for operations research on existing company products."
---

# Market Product Selection Research

This skill is the only allowed Hermes route for `research_type: product_selection`. Never invoke or imitate `market-operations-research` or `market-analysis`. Treat every action as a resumable stage under one `request_id`.

## Load only the applicable contract

- Before `collect_raw` or a retry, read [references/pagination-cache.md](references/pagination-cache.md).
- Before `collect_raw` or `clean_after_raw`, read [references/workbook-contract.md](references/workbook-contract.md).
- Before `build_data_summary` or `accept_data_review`, read [references/data-summary-contract.md](references/data-summary-contract.md).
- Before `request_segmentation` or `generate_segment_report`, read [references/segmentation-report-contract.md](references/segmentation-report-contract.md).
- For every action and response, follow [references/state-machine.md](references/state-machine.md).

## Actions

### `collect_raw`

`keyword_type` controls workflow only, never provider matchType. Missing means `broad` for existing tasks. For `broad`, follow the raw-data-ready and cleaning-keyword flow below. For `exact`, finish the same complete raw export, then skip automatic cleaning:

1. Run `scripts/prepare_manual_review.py --input raw.xlsx --output manual-review.xlsx`. Preserve every source row, order and value; do not invoke `clean_market_workbook.py`, title filtering, normalization or automatic removal.
2. Run `scripts/embed_cleaned_images.py --input manual-review.xlsx --output cleaned.xlsx --cache-dir <this-task-image-cache>`. Embed images in the image column for every product, retaining URLs. Failed downloads retain rows with explicit failure reasons.
3. Run `scripts/prepare_manual_review.py --input raw.xlsx --output cleaned.xlsx --verify`. Copy its actual JSON output into `summary.manual_review_audit`. On failure, do not declare review-ready. Disclose failed image rows; a nonempty workbook with zero embedded images is rejected.
4. Return only `cleaned_xlsx` at the assigned cleaned upload target, `status: awaiting_review`, `stage: clean_review`. Ask the user to inspect embedded images, delete unrelated rows and upload the reviewed workbook. Do not require cleaning keywords. Stop. Run `validate_response.py collect_raw response.json --keyword-type exact`.

The raw-only return below applies only to `broad`. Incomplete collection stops at `collect_partial` for both modes, before preparing a review workbook.

Query the keyword market with SellerSprite `competitor_lookup`. **Fixed parameters are enforced by the collector itself**: `matchType=3` (exact 精准匹配) only — `matchType=2` is a fuzzy OR broad pool and the script refuses to start with it (empirically: `rebar stakes` mt2 = 19,876 rows of stakes/staples noise vs mt3 = 217 relevant rows); `size=100` and `variation=Y` are likewise enforced. Run `scripts/collect_market_workbook.py`, which:

- namespaces every cached page under the **parameter hash** — `cache/sellersprite/competitor_lookup/{param_hash}/page-0001.json` — covering tool/keyword/marketplace/month/matchType/variation/size/returnFields/sort, so a parameter change can never read stale pages from an old keyword/month/site/matchType (manifest.json lives in the same namespace);
- fetches page 1 as the pages/total/size baseline, probes the reachable range, then validates every page: `code == OK`, response page equals the requested page, item count never exceeds the requested size, no empty page inside the provider range, **`data.pages` and `data.total` match the page-1 baseline**, and page fingerprints (full ordered ASIN list + count) never duplicate another page; a pages/total conflict triggers one serial page-1 refresh and a re-judgement, then stops `partial` if the conflict persists;
- schedules page fetches with at most 2 in-flight requests and a serial retry window per failing page, so a failure never fans out to dozens of later pages; after retry exhaustion it cancels queued work, records in-flight results and any unrequested pages, and stops resumably as `partial` — never truncates and never renames a partial page set as "full";
- writes page JSON and manifest atomically (temp file + fsync + `os.replace`), so a half-written file from an interruption is detected as invalid and only that page is refetched;
- the provider serves at most 20 pages at `size=100` (≈2,000 rows); when the reachable depth is exceeded the collector stops at `collect_raw` with `status: partial`, never proceeding to cleaning.

After a `complete` collection, run `scripts/build_raw_market_workbook.py`, which **rejects the build unless the namespace `manifest.json` verifies**: `status == complete`, a param_hash recomputed from the fixed formal parameters (tool/keyword/marketplace/month/matchType=3/variation=Y/size=100/real returnFields/sort=None) equals both the cache dir name and `manifest.param_hash`, parameter fields match the request, `successful_pages == 1..provider_pages`, `failed_pages`/`cancelled_pages`/`unrequested_pages` empty, `snapshot_changed` false, page-1 `total == manifest.rows_total`, and `unique_asins` equals the actual merged dedup count — plus page-level validations (code/page/items 1..100/pages-total consistency/continuity/filename agreement/duplicate-fingerprint). Export every unique product row using the approved 38 key columns; keep image URLs and do not embed images. Return only `raw_xlsx`, `status: needs_input`, `stage: raw_data_ready`. If collection ended partial, return no artifact with `status: needs_input`, `stage: collect_partial`.

Fix2.2 收口语义：每一次真实 MCP 请求（initial/probe/page/retry/refresh）与缓存命中都写入 `manifest.request_audit`（page/purpose/attempt/started_at/completed_at/result/error_type/cache_hit）；`requested_pages` 只由真实发出请求的页码生成。manifest 在请求开始/结束、页面成功、失败、重试、缓存命中、损坏缓存清除、future 取消、最终状态事件后立即原子落盘。续传时缓存页必须通过增强校验（code/page/items 1..100/pages/total 与基准一致/指纹不与其他页重复），异常缓存被清除并只补拉对应页。page 1 刷新若证明市场快照变化则返回 `partial` 并记录 `snapshot_changed`（不混新旧快照），下一次运行清理该参数命名空间并重新完整采集。取消成功且未开始执行的 future 记 `cancelled_pages`，绝不进 `failed_pages`。

Fix2.3 收口：`returnFields` 强制等于正式完整 38 列字段、`sort` 强制为 None（启动即拒绝，防 param_hash 漂移）；续传成功补齐后 `cancelled_pages`/`unrequested_pages` 自动清除（不得残留导致 complete 被 global_validate 误判）；snapshot_changed 清理时 `request_audit`/`retry_lineage`/`timestamps` 历史审计**保留**，不静默丢失（仅重置当前快照页状态）。

### `clean_after_raw`

Require `cleaning_keywords`. Reuse the completed raw-page cache. Run `scripts/clean_market_workbook.py`, then download and embed images only for retained rows with `scripts/embed_cleaned_images.py`. Return only `cleaned_xlsx`, `status: awaiting_review`, `stage: clean_review`. Stop; do not build a summary or report.

### `build_data_summary`

Require the user-uploaded reviewed cleaned workbook. It is the only row-membership authority. Copy `assets/golden/选品数据汇总模板.xlsx`; never carry sample values. Normalize specifications and fill monthly sales, quarterly prices, attributes, evidence, and status values using the data-summary contract. After every value has reached its final state, run `scripts/finalize_data_summary_styles.py <review.xlsx>` and then `scripts/validate_data_summary.py <review.xlsx>`; never return a workbook whose review highlighting does not match its final cell text. Return only `review_xlsx`, `status: awaiting_review`, `stage: data_review`. Do not generate Markdown or conclusions. Stop for the second human review.

### `accept_data_review`

Require the user-uploaded reviewed data-summary workbook. Validate that it is the modification of this request's own `review.xlsx`, preserves the authoritative ASIN membership and locked structure, contains no `待人工审核` or `AI图片识别，待复核` cells, and has no unexplained blanks in required data cells. Do not re-query or overwrite any reviewed value. If it passes, persist it as the sole final-analysis authority, return no artifact with `status: needs_input`, `stage: segmentation_rule_selection`, and ask the user to choose an existing rule title or provide a custom rule. If the upload belongs to another task, changes the authoritative membership/locked structure, or otherwise cannot be accepted, return no artifact with `status: needs_input`, `stage: data_review`, `summary.status: data_review_rejected`, and a precise instruction to upload the corrected workbook; do not mark the task failed and do not advance to segmentation.

### `generate_segment_report`

Require the accepted reviewed data-summary workbook and either `segmentation_rule_title` or `custom_segmentation_rules`. Reviewed cells remain authoritative and may never be silently overwritten. Apply the selected rule and run the outlier/evidence gate in the segmentation-report contract before writing any conclusion. Re-query SellerSprite/Keepa/Amazon only to verify suspicious metrics; preserve the returned evidence and any conflicts. If a material outlier cannot be verified, return no final artifact with `status: needs_input`, `stage: outlier_review`, and explain the exact metric and missing/conflicting evidence. A user retry at this stage repeats verification from the saved cache and only refreshes unresolved evidence.

When every material outlier is verified, produce exactly two final artifacts: the expanded `xlsx` and `report_zip`. The workbook contains the overall analysis plus one ordered detail sheet per configured submarket. The ZIP contains one overall Markdown report plus one Markdown report per submarket. Run `scripts/validate_final_outputs.py <xlsx> <report.zip>` for the built-in rebar rule. For a custom rule, repeat `--segment-sheet <actual ordered sheet name>` once per configured submarket so the validator enforces the dynamic count and order. Then run `scripts/validate_response.py` before returning `status: completed`, `stage: completed`.

## Hard boundaries

- Metadata concurrency is 2 pages; image concurrency is at most 8 files.
- A failed page is unknown, never an empty market. Retry only the failed page and stop resumably after exhaustion.
- Do not infer missing facts or silently convert conflicts. Preserve evidence and status vocabulary.
- `数据源无记录` is unknown, never zero. `未上架` may be zero only when an exact listing date proves the ASIN was unavailable for that whole comparison period.
- `clean_review` and `data_review` are hard pauses. No final report may exist before both are approved and segmentation rules are supplied.
- Use company brands exactly as `MYSIT`, `AAGUT`, `OK5STAR`, `VVOKGO`, `EUOKOK`; exclude MYSIT from rebar-stakes company share.
- Return exactly one JSON object and run `scripts/validate_response.py <action> <response.json>` before returning.

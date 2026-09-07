# Input and output contract

## Input envelope

```json
{
  "action": "clean | research_after_review | research | report_after_data_review | capability_check",
  "request_id": "mr-...",
  "product_name": "钢筋钉",
  "marketplaces": ["US"],
  "period_end": "latest",
  "cleaning_keywords": ["stakes"],
  "user_message": "请清洗并开始",
  "review_approved": false,
  "data_review_approved": false,
  "review_message": null,
  "input_files": [],
  "artifact_upload_targets": [],
  "keywords": {},
  "category_ids": {},
  "competitor_asins": {},
  "attribute_dimensions": ["颜色", "形状", "尺寸（ft）", "直径", "数量（pcs）"],
  "exclusion_rules": [],
  "coverage_target": {"max_asins_per_market": 300, "trend_months": 19},
  "cache_policy": "reuse_first",
  "report_language": "zh-CN"
}
```

`request_id`, `product_name`, and at least one marketplace are required. When `input_files` is non-empty, `cleaning_keywords` is required for `clean`; `research_after_review` additionally requires `review_approved: true`. `report_after_data_review` requires exactly one `reviewed_data_summary` input and `data_review_approved: true`.

### HTTP-layer validation boundary

The FastAPI caller validates uploaded operations requests before creating a job. An upload without `cleaning_keywords` returns HTTP 422, creates no job, and must not call Hermes. `needs_input` is reserved for business ambiguity discovered after a valid job was created; it is not the response for a missing mandatory upload field.

## Common response envelope

Return one JSON object only with these keys: `schema_version`, `request_id`, `skill`, `status`, `stage`, `progress`, `assistant_message`, `summary`, `marketplaces`, `conclusions`, `data_quality`, `cleaning_audit`, `status_cell_audit`, `evidence_index`, `artifacts`, `warnings`, `errors`, and `needs_input`.

Allowed statuses are `completed`, `partial`, `awaiting_review`, `needs_input`, and `failed`.

## Cleaning response

`action: clean` must return `status: awaiting_review`, one `cleaned_xlsx` COS artifact, and a `cleaning_audit` with input/output row counts, duplicate/irrelevant/invalid removal counts, Unknown-brand count, outlier count, image-preservation result, and row-level removal reasons.

The response message must be:

`人工审核标准：根据图片列的内容判断是否是同类产品，相同类做保留，不相关就删除。\n请审核当前已清洗完成的表格，审核通过没有修改请回复：继续执行。如果需要修改请直接上传修改后的文件回复：已修改，继续执行`

The artifact record must use `type: cleaned_xlsx`, `storage: cos`, the assigned object key, original filename metadata, positive `size_bytes`, and a lowercase 64-character SHA-256.

## Data-review response

After research, if `待人工审核` or `AI图片识别，待复核` is non-zero, return `status: awaiting_review`, `stage: data_review`, exactly one `review_xlsx`, and no Markdown artifact or conclusions. Include a reconciled `status_cell_audit` and this guidance:

`数据汇总表仍包含“待人工审核”或“AI图片识别，待复核”数据，暂不生成市场分析报告。\n请下载并人工核对数据汇总表，修改完成后上传该表并回复：已修改，继续生成报告。`

## Final response

The final response must contain exactly one `xlsx` and one `md` artifact. The `xlsx` is the approved five-sheet data-summary workbook; the `md` is the operations report. Do not return a market-access workbook or selection report.

Every final response must include `status_cell_audit` with zero unexplained blanks and the exact four-status vocabulary from the data-summary contract. Both `待人工审核` and `AI图片识别，待复核` must equal zero. `summary.status_cell_counts` must reconcile with it. The summary must also break out status counts for monthly sales, quarterly price, and product attributes. `conclusions` may contain operational observations only and must cite current-task metric/evidence IDs.

## Capability check

Return discovered exact tool identifiers and schemas, batching/pagination limits, cache/artifact support, vision helper availability, and missing capabilities. Do not create paid resources or expose credentials.

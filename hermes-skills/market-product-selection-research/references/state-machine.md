# Product-selection state machine

## Common envelope

Return these keys: `schema_version`, `request_id`, `skill`, `status`, `stage`, `progress`, `assistant_message`, `summary`, `data_quality`, `cleaning_audit`, `evidence_index`, `artifacts`, `warnings`, `errors`, and `needs_input`.

Use `schema_version: "3.0"` and `skill: "market-product-selection-research"`. Never return signed URLs, credentials, local paths, or cache paths.

## Transitions

| Action | Required input | Status | Stage | Artifact set |
|---|---|---|---|---|
| `collect_raw` (complete) | keyword, marketplace | `needs_input` | `raw_data_ready` | exactly `raw_xlsx` |
| `collect_raw` (complete, keyword_type=exact) | keyword, marketplace; preserve rows and embed images | `awaiting_review` | `clean_review` | exactly `cleaned_xlsx` |
| `collect_raw` (partial) | keyword, marketplace | `needs_input` | `collect_partial` | none |
| `clean_after_raw` | cleaning_keywords | `awaiting_review` | `clean_review` | exactly `cleaned_xlsx` |
| `build_data_summary` | reviewed cleaned upload | `awaiting_review` | `data_review` | exactly `review_xlsx` |
| `accept_data_review` (accepted) | matching reviewed summary upload | `needs_input` | `segmentation_rule_selection` | none |
| `accept_data_review` (rejected) | wrong-task or invalid reviewed summary upload | `needs_input` | `data_review` | none |
| `generate_segment_report` (verified) | accepted summary + rules | `completed` | `completed` | exactly `xlsx` and `report_zip` |
| `generate_segment_report` (unresolved outlier) | accepted summary + rules | `needs_input` | `outlier_review` | none |

Invalid transitions return `needs_input` with no artifact and a precise corrective message. Do not jump stages. `collect_raw (partial)` — pagination incomplete, provider depth limit, or pages conflict — must stop before cleaning; retry collection with corrected parameters (e.g. exact match type) rather than continuing the state machine.

For `accept_data_review (rejected)`, set `summary.status: data_review_rejected`, explain the concrete mismatch, and instruct the user to upload the corrected workbook. It is a recoverable input rejection, not a failed task. Never return the rejected upload as an artifact and never expose conclusions.

## Required messages

For `keyword_type=exact`, the raw-ready message does not apply. Require an explicit 人工审核 instruction to download the embedded-image workbook, retain similar products, delete unrelated rows, then upload the reviewed workbook. Include `summary.manual_review_audit` from the real workbook verifier. Missing keyword_type retains broad behavior. Both modes retain the clean_review human approval boundary.

Raw ready:

`原始产品市场数据文件已生成，请在右侧下载，数据清洗请输入需要清洗的关键词，我会按现有的清洗规则进行数据清洗`

Cleaning review:

`人工审核标准：根据图片列的内容判断是否是同类产品，相同类做保留，不相关就删除。\n请审核当前已清洗完成的表格，审核通过后请上传审核后的文件并回复：已修改，继续执行`

Data review:

`数据汇总表已生成，请下载并人工核对所有待复核数据。修改完成后请上传审核后的数据汇总表并回复：已修改，继续执行`

Segmentation selection:

`数据汇总审核已通过。请选择或输入您需要的细分市场报告规则。可直接输入已有规则标题，例如“钢筋钉细分规则”；自定义规则请按“规则名称、划分维度、各细分区间、未匹配项处理方式”提供。`

## COS object keys

Use only assigned targets:

- raw: `market-research/{request_id}/reports/raw.xlsx`
- cleaned: `market-research/{request_id}/reports/cleaned.xlsx`
- data review: `market-research/{request_id}/reports/review.xlsx`
- final workbook: `market-research/{request_id}/reports/report.xlsx`
- final Markdown package: `market-research/{request_id}/reports/report.zip`

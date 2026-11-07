---
name: market-product-selection-research
description: 分阶段执行亚马逊新品选品流程：采集 SellerSprite 关键词全部结果页，导出原始数据，清洗并嵌入保留产品图片，建立可审计数据汇总表，暂停等待两次人工审核和细分规则，再生成细分选品报告。不得用于公司现有产品的运营调研。
---

# 市场调研－选品（中文阅读版）

此 Skill 是 `research_type: product_selection` 唯一允许的 Hermes 路由。不得调用或模仿 `market-operations-research`、`market-analysis`。每个操作都是同一 `request_id` 下可恢复的阶段。

## 只加载适用契约

- `collect_raw` 或重试前：`references/pagination-cache.md`。
- `collect_raw` 或 `clean_after_raw` 前：`references/workbook-contract.md`。
- `build_data_summary` 或 `accept_data_review` 前：`references/data-summary-contract.md`。
- `request_segmentation` 或 `generate_segment_report` 前：`references/segmentation-report-contract.md`。
- 每次操作和响应均遵循 `references/state-machine.md`。

## 操作

### `collect_raw`：采集原始数据

`keyword_type` 仅控制工作流，不改变供应商 matchType。旧任务缺省为 `broad`。泛词 `broad` 走下述原始数据就绪和清洗关键词流程；精准词 `exact` 完成相同的完整原始导出后，跳过自动清洗：

1. 运行 `scripts/prepare_manual_review.py --input raw.xlsx --output manual-review.xlsx`。保留全部原始行、顺序和值，不得调用 `clean_market_workbook.py`、标题过滤、规范化或自动删除。
2. 运行 `scripts/embed_cleaned_images.py --input manual-review.xlsx --output cleaned.xlsx --cache-dir <this-task-image-cache>`。每个产品的图片列嵌入图片并保留 URL；下载失败保留行并明确原因。
3. 运行 `scripts/prepare_manual_review.py --input raw.xlsx --output cleaned.xlsx --verify`。将实际 JSON 输出写入 `summary.manual_review_audit`。失败不得声明可审核；披露图片失败行，非空表零嵌入图片必须拒绝。
4. 仅将 `cleaned_xlsx` 返回到指定清洗文件上传目标，设置 `status: awaiting_review`、`stage: clean_review`。请用户检查嵌入图片、删除无关行并上传审核后的表格；不要求清洗关键词。暂停。运行 `validate_response.py collect_raw response.json --keyword-type exact`。

下述仅返回原始表的流程只适用于 `broad`。两种模式采集不完整均停在 `collect_partial`，不得先准备审核表。

通过 SellerSprite `competitor_lookup` 查询关键词市场。采集器强制固定参数：只能 `matchType=3`（精准匹配），不能 `matchType=2`（模糊 OR 泛池），否则脚本拒绝启动。实测 `rebar stakes` 的 mt2 返回 19,876 行地钉/订钉噪声，而 mt3 为 217 行相关结果。`size=100` 和 `variation=Y` 也被强制固定。执行 `scripts/collect_market_workbook.py`，其行为为：

- 按参数哈希隔离缓存：`cache/sellersprite/competitor_lookup/{param_hash}/page-0001.json`，覆盖 tool/keyword/marketplace/month/matchType/variation/size/returnFields/sort，参数变化不得读到旧词、月份、站点或 matchType 的页面。`manifest.json` 位于同一命名空间。
- 第一页作为 pages/total/size 基准，探测可达范围后逐页校验：`code == OK`、响应页码等于请求页码、条数不超请求 size、供应商范围内无空页、`data.pages` 和 `data.total` 与第一页一致、完整有序 ASIN 列表和数量组成的页面指纹不与其他页重复。pages/total 冲突触发一次串行第一页刷新并重判，仍冲突则 `partial`。
- 最多同时两页请求，失败页进入串行重试窗口，不得扩散成大量后续页请求。重试耗尽后取消排队工作，记录在途结果及未请求页，以可恢复的 `partial` 停止，不截断、不把部分数据改称完整。
- 页面 JSON 和 manifest 原子写入（临时文件 + fsync + `os.replace`）。中断造成半写入时识别为无效，只重新请求该页。
- 供应商在 `size=100` 时最多提供 20 页，约 2,000 行。超过可达深度时停在 `collect_raw`、`status: partial`，不进入清洗。

采集 `complete` 后执行 `scripts/build_raw_market_workbook.py`。命名空间的 `manifest.json` 不满足以下条件必须拒绝构建：

- `status == complete`；按正式固定参数 tool/keyword/marketplace/month/matchType=3/variation=Y/size=100/真实 returnFields/sort=None 重算的 param_hash，同时等于缓存目录名和 `manifest.param_hash`。
- 参数与请求一致，`successful_pages == 1..provider_pages`，`failed_pages`、`cancelled_pages`、`unrequested_pages` 均空，`snapshot_changed` 为 false。
- 第一页 `total == manifest.rows_total`，`unique_asins` 等于实际合并去重数量。
- 逐页校验 code/page/items 1..100/pages-total 一致性/连续性/文件名对应/指纹不重复。

按批准的 38 个关键列导出所有唯一产品行，保留图片 URL，不嵌图。仅返回 `raw_xlsx`、`status: needs_input`、`stage: raw_data_ready`。采集为 partial 则不返回产物，设置 `status: needs_input`、`stage: collect_partial`。

Fix2.2 收口语义：每一次真实 MCP 请求（initial/probe/page/retry/refresh）与缓存命中都写入 `manifest.request_audit`（page/purpose/attempt/started_at/completed_at/result/error_type/cache_hit）；`requested_pages` 只由真实发出请求的页码生成。manifest 在请求开始/结束、页面成功、失败、重试、缓存命中、损坏缓存清除、future 取消、最终状态事件后立即原子落盘。续传时缓存页必须通过增强校验（code/page/items 1..100/pages/total 与基准一致/指纹不与其他页重复），异常缓存被清除并只补拉对应页。page 1 刷新若证明市场快照变化则返回 `partial` 并记录 `snapshot_changed`，不混新旧快照；下一次运行清理该参数命名空间并重新完整采集。取消成功且未开始执行的 future 记 `cancelled_pages`，绝不进 `failed_pages`。

Fix2.3 收口：`returnFields` 强制等于正式完整 38 列字段，`sort` 强制为 None；不满足启动即拒绝，防 param_hash 漂移。续传成功补齐后，`cancelled_pages`、`unrequested_pages` 自动清除，不得残留导致 complete 被 global_validate 误判。snapshot_changed 清理时保留 `request_audit`、`retry_lineage`、`timestamps` 历史审计，只重置当前快照页状态，不静默丢失。

### `clean_after_raw`：原始数据后清洗

要求 `cleaning_keywords`。复用完整原始页缓存，运行 `scripts/clean_market_workbook.py`，再用 `scripts/embed_cleaned_images.py` 仅下载并嵌入保留行图片。只返回 `cleaned_xlsx`、`status: awaiting_review`、`stage: clean_review`。暂停，不建汇总或报告。

### `build_data_summary`：建立数据汇总

要求用户上传已审核的清洗表，且以它作为唯一成员行权威。复制 `assets/golden/选品数据汇总模板.xlsx`，不得带入示例值。规范化规格，并依据数据汇总契约填写月销量、季度价格、属性、证据与状态。所有值到达最终状态后，先运行 `scripts/finalize_data_summary_styles.py <review.xlsx>`，再运行 `scripts/validate_data_summary.py <review.xlsx>`。审核高亮与最终单元格文本不一致的表不得返回。仅返回 `review_xlsx`、`status: awaiting_review`、`stage: data_review`。不得生成 Markdown 或结论；等待第二次人工审核。

### `accept_data_review`：接受数据审核

要求用户上传已审核的数据汇总表。校验它是本请求 `review.xlsx` 的修改版，保留权威 ASIN 成员和锁定结构，无 `待人工审核`、`AI图片识别，待复核` 单元格，必填数据无不明空白。不得重新查询或覆盖已审核值。通过后保存为唯一最终分析权威；不返回产物，设置 `status: needs_input`、`stage: segmentation_rule_selection`，请用户选规则标题或提供自定义规则。文件来自别的任务、改变权威成员/锁定结构或其他原因不合格时，不返回产物，设置 `status: needs_input`、`stage: data_review`、`summary.status: data_review_rejected`，准确说明如何上传修正版；不得把任务标失败，也不得前进到细分。

### `generate_segment_report`：生成细分报告

要求已接受的数据汇总表，以及 `segmentation_rule_title` 或 `custom_segmentation_rules`。已审核单元格始终权威，不得静默覆盖。先应用规则和细分报告契约的异常值/证据门禁，再写结论。重新查询 SellerSprite/Keepa/亚马逊仅用于核验可疑指标，保留证据和冲突。重大异常无法验证时，不返回最终产物，设置 `status: needs_input`、`stage: outlier_review`，说明具体指标和缺失/冲突证据。此阶段重试从保存缓存重复核验，仅刷新未解决证据。

所有重大异常通过后，恰好生成两个最终产物：扩展 `xlsx` 和 `report_zip`。工作簿含总体分析及每个已配置子市场的有序明细表；ZIP 含总体 Markdown 及每个子市场的 Markdown。内置钢筋地钉规则运行 `scripts/validate_final_outputs.py <xlsx> <report.zip>`；自定义规则为每个子市场按顺序重复 `--segment-sheet <actual ordered sheet name>`，校验动态数量和顺序。随后运行 `scripts/validate_response.py`，返回 `status: completed`、`stage: completed`。

## 硬边界

- 元数据并发为 2 页；图片并发最多 8 个文件。
- 页面失败表示未知，不代表市场为空。只重试失败页，耗尽后可恢复地暂停。
- 不推断缺失事实、不静默转换冲突，保留证据和状态词汇。
- `数据源无记录` 是未知，不是零。只有准确上架日期证明 ASIN 在整个比较期间不可售，`未上架` 才可视为零。
- `clean_review` 和 `data_review` 均为硬暂停；两次批准及细分规则提供前，不得有最终报告。
- 公司品牌准确使用 `MYSIT`、`AAGUT`、`OK5STAR`、`VVOKGO`、`EUOKOK`；钢筋地钉公司份额排除 MYSIT。
- 返回恰好一个 JSON 对象，并在返回前运行 `scripts/validate_response.py <action> <response.json>`。

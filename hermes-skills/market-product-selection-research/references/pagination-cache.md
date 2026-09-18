# SellerSprite pagination and resume contract (Fix2.3)

Fix2.3 增量：returnFields 强制等于正式完整字段、sort 强制 None（启动拒绝，防 param_hash
漂移）；续传成功补齐后 cancelled_pages/unrequested_pages 自动清除；snapshot_changed 清理
命名空间时 request_audit/retry_lineage/timestamps 历史审计保留，不静默丢失（仅重置页/基准/
请求状态）。

Fix2.2 增量（在 Fix2.1 全量语义之上）：

1. **request_audit**: manifest.request_audit 记录每一次真实 MCP 请求（purpose ∈
   initial/probe/page/retry/refresh；每次请求先写 result=in_flight 条目，完成后追加
   success/failed 条目）与缓存命中条目（purpose=cache_hit, cache_hit=true, 无 HTTP）。
   条目字段: page/purpose/attempt/started_at/completed_at/result/error_type/cache_hit。
   requested_pages 仅由真实请求页生成（cache_hit 不计、未提交页不计）。
2. **逐步原子持久化**: manifest 在以下事件后立即原子保存——请求开始(in_flight)与结束、
   页面成功缓存、页面失败、重试、缓存命中、损坏缓存被清除、future 被取消、最终
   complete/partial。进程中途退出后 manifest 反映已成功/失败/取消/未请求页。
3. **异常缓存续传修复**: 基准建立后 valid_cached 检查 code==OK / data.page==文件名 /
   items 为 list 且 1..size / data.pages==基准 / data.total==基准 / 全页指纹不与其他缓存页
   重复。不符合即从 successful_pages 移除、删除缓存、加入待补拉集合；续传只重拉异常页
   （total 改错 / 重复指纹 / 101 条 / code 改错 / 损坏 JSON 均能恢复 complete）。
4. **page 1 刷新语义**: 刷新返回 'same'（pages/total 未变）-> 继续重判冲突页；
   'changed'（市场快照变化）-> 本批 partial + manifest.snapshot_changed=true +
   base_snapshot 记录原基准，不更新 base、不写新 page1、不混新旧快照；下一次运行检测到
   snapshot_changed 时清理本参数命名空间并重新完整采集。
5. **future 分类**: 取消成功且未实际开始的 future -> cancelled_pages/unrequested，
   不进 failed_pages；只有已开始且失败的请求进 failed_pages。

以下为 Fix2.1/Fix2 基线契约，全部继续适用。

## Query identity — parameter-hash cache namespaces

Every collection run belongs to a cache namespace:

```
{task-dir}/cache/sellersprite/competitor_lookup/{param_hash}/
    page-0001.json
    page-0002.json
    ...
    manifest.json
```

`param_hash = sha256(params)` where `params` covers **tool, keyword, marketplace, month,
matchType, variation, size, returnFields, sort**. A change to any of these values creates a
new namespace; stale pages from an old keyword/month/site/matchType can never be read by a
new task. Old namespaces are kept for audit but never mixed into a new run. `manifest.json`
lives inside the same namespace, so manifests are isolated exactly like page files.

**Match type is part of the identity and the query semantics.** The collector enforces
`matchType=3` (exact / 精准匹配), `size=100`, `variation=Y` and refuses to start otherwise
(argparse error). `matchType=2` is a fuzzy OR broad pool — for multi-word keywords it matches
a huge unrelated universe (empirically 2026-08 US `rebar stakes` mt2 = 19,876 rows, page 1
dominated by landscape staples / beach blankets / gazebos / work shirts; mt3 = 217 relevant
rows). Never collect from an mt2 pool.

## Provider pagination facts (verified 2026-09-03, US marketplace)

- `size=100`: pages 1..20 are reliable (correct `data.page`, 100 items, distinct full-page
  fingerprints). Requests for page ≥ 21 (`offset` ≥ 2,000) are answered with a fixed fallback
  page that does **not** match the request: observed `requested 21 → data.page=40,
  data.size=50, items=50`, identical fingerprint for requested 21/22/40. `data.pages` on such
  fallback responses is re-reported in a different size semantics (398 for size=50 vs 199 for
  size=100) while `data.total` stays constant.
- Provider reachable depth at `size=100` is therefore **20 pages ≈ 2,000 rows**, even when
  `data.total` is far larger.
- Out-of-range page requests (`page` > `data.pages`) return `data.page = data.pages` with
  `items = []`.
- A pool whose `data.pages ≤ 20` (e.g. mt3 exact 217 rows → 3 pages) is fully reachable with
  no boundary problem.

## Per-response validation (mandatory, every request)

Reject the page (do not cache) when any of the following holds:

1. `code != "OK"`.
2. `data.page != requested page` — server page/fallback mismatch.
3. `len(items) > requested size`.
4. `items` empty while `page ≤ data.pages` (empty page inside the provider range).
5. `data.pages != page-1 baseline pages`, or `data.total != page-1 baseline total`
   (pages/total consistency; page 1 establishes the baseline).
6. Page fingerprint equals any previously successful page's fingerprint. Fingerprint =
   sha256 of the **full ordered upper-cased ASIN list** plus the item count (not just the
   first three ASINs), which lowers both false positives and false negatives.

## pages/total conflict handling

- On a pages/total conflict the collector performs **one serial page-1 refresh**, updates the
  baseline from the refreshed page, and re-judges the conflicting page.
- If the conflict persists after the refresh, the run stops resumably as `partial`
  (`stage: collect_partial`, no raw workbook, no cleaning).

## Collection

1. Run `scripts/collect_market_workbook.py` with fixed parameters (`matchType=3`, `size=100`,
   `variation=Y`) and the full field list. Do not hand-roll pagination in the conversation.
2. The script fetches page 1 (baseline), probes the reachable range
   (page min(21, provider_pages)), then fetches the remaining pages with **bounded
   scheduling**: at most 2 in-flight requests; when a page fails it enters a serial retry
   window during which no new pages are submitted — a failing page never fans out to dozens
   of later pages; after retry exhaustion (3 attempts) queued work is cancelled, in-flight
   results are waited for and recorded, and any never-submitted pages are recorded as
   `unrequested_pages`.
3. Every successful raw response is validated (see above) and written atomically
   (temp file in the same directory + flush/fsync + `os.replace`). A half-written file from
   an interruption is invalid JSON and is treated as a missing page: only that page is
   refetched on resume.
4. `manifest.json` (same directory, also written atomically) keeps: parameter hash, params,
   keyword, marketplace, month, match type, size, variation, `status`
   (`running|complete|partial`), `failure_reason`, requested/successful/failed/unrequested
   pages, provider `pages`/`total`, unique/duplicate ASIN counts, timestamps, retry lineage.
5. `status: partial` is the terminal state for this run when any page is unrecoverable, when
   the provider pagination depth limit is hit, when pages/total conflicts persist, or when the
   final global validation fails. A partial run must **not** proceed to `clean_after_raw`.

## Resume

- Before every call, validate the matching successful page cache and skip it when valid
  (file exists, `data.page == filename page`, non-empty items, `code == OK`).
- On process restart, request only absent, invalid, or failed pages.
- A completed collection requires every page 1..provider_pages successful and passing all
  per-response validations.
- Never truncate to the first N pages and rename the result "full". Provider page count is
  the stopping condition only when it is actually reachable.

## Final global validation (before `complete`)

Before marking `complete`, re-validate the whole namespace:
- pages 1..provider_pages contiguous, no extra page beyond provider_pages;
- every `page-NNNN.json` contains `data.page == NNNN`;
- every page's `pages`/`total` equals the baseline;
- no empty page; no duplicate full-page fingerprint; no failed page;
- ASIN dedup statistics match the merged count recorded in the manifest.

## Build

`scripts/build_raw_market_workbook.py` re-validates from the namespace cache **and** the
manifest before merging; any violation raises and no workbook is produced. Manifest checks:
- `manifest.status == complete`;
- params keyword/marketplace/month match the CLI args, matchType=3 / size=100 / variation=Y;
- cache dir name equals `manifest.param_hash`;
- `successful_pages == [1..provider_pages]`, `failed_pages` empty;
- `manifest.unique_asins == actual merged dedup count`.

Page checks (unchanged from Fix2): filename page == `data.page`, ≤ 100 items, no empty page
with `page ≤ provider_pages`, no page beyond `provider_pages`, no duplicate fingerprint,
pages 1..provider_pages all present. Merge rows in page/rank order; deduplicate by uppercase
ASIN keeping the first occurrence; report provider total, merged unique ASINs, and duplicate
count distinctly.

## Status vocabulary

- `complete`: 1..provider_pages all cached and validated + global validation passed →
  eligible for `raw_data_ready`.
- `partial`: any unrecoverable failure / provider depth limit / pages-total conflict /
  global-validation failure → return no `raw_xlsx`, stage `collect_partial`, do not clean.

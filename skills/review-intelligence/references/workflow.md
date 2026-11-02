# Workflow

## Development stage

Codex is the executor. The implemented `plan` command performs no semantic LLM analysis:

```text
XLSX/CSV → normalize fields → validate → content_hash → deduplicate
→ per-ASIN file cache → dataset tier → token-aware FULL batch plan
→ checkpoint + manifest → planning workbook
```

Run from the skill directory:

```powershell
python scripts/run_review_intelligence.py plan --input <reviews.xlsx> --asin <ASIN> --workspace <directory> --node <node.exe> --node-modules <node_modules>
```

Choose a mode explicitly when not using FULL:

```powershell
# Deterministic stratified direction-finding; planned coverage is disclosed.
python scripts/run_review_intelligence.py plan ... --mode FAST --fast-max-reviews-per-asin 200

# Reuse only matching completed analysis keys.
python scripts/run_review_intelligence.py plan ... --mode INCREMENTAL --analysis-index <analysis-index.jsonl> --model-id <id> --model-version <version> --prompt-version <version> --taxonomy-version <version>
```

For multiple files, pass `--input` and `--asin` repeatedly in matching order. A filename beginning with a 10-character ASIN may supply the ASIN when `--asin` is omitted.

Completion status `planned_no_llm` means ingestion and planning succeeded; it is not an analysis result.

Validate the execution engine without a model:

```powershell
python scripts/run_review_intelligence.py execute-fake --run-dir <runs/run_id> --concurrency 4 --max-attempts 3
```

The resulting status `fake_validated_no_semantic_result` proves only orchestration behavior. Re-running the same command resumes from checkpoint and skips completed batches. A different model/prompt version must not reuse completed outputs.

Execute a reviewed plan against the confirmed development Ollama service:

```powershell
python scripts/run_review_intelligence.py execute-local --run-dir <run-dir> --endpoint <OLLAMA_API_CHAT_URL> --model-id <MODEL_ID> --model-version <MODEL_VERSION> --concurrency 2 --timeout-seconds 300
```

Planning never calls the model. `execute-local` is an explicit separate action and validates that every result and evidence quote maps back to its source review.

After execution, normalize and aggregate completed outputs:

```powershell
python scripts/run_review_intelligence.py summarize --run-dir <run-dir> --product-asin <ASIN> --competitor-asin <ASIN> --keyword-data <西柚关键词缓存.json> --product-data <商品缓存.json> --output <细标签分析结果.json>
python scripts/consolidate_labels.py --input <细标签分析结果.json> --output <标签归一映射.json> --endpoint <Ollama API> --model <模型ID> --model-version <版本>
python scripts/run_review_intelligence.py summarize --run-dir <run-dir> --product-asin <ASIN> --competitor-asin <ASIN> --keyword-data <西柚关键词缓存.json> --product-data <商品缓存.json> --label-map <标签归一映射.json> --output <中文分析结果.json>
```

Then pass the JSON to `scripts/build_chinese_report.mjs`. The generated workbook uses Chinese filenames, sheet names and business columns, and includes source evidence and product/competitor rate differences.

## ASIN 与变体归属

市场调研导入与人工 ASIN 是两种不同入口：

- 人工 ASIN：不按市场型号条件预过滤。先保留父/子 ASIN 关系（父 ASIN 自身也作为一个可分析 ASIN），再将完整评论池交给后续报表筛选。
- 市场细分：使用细分市场返回的动态目标属性作为分析前条件。只有明确匹配的评论进入该细分市场的五维/16维统计；缺字段、冲突或无法唯一归属的评论保留在 `评论子体归属` 审计中，不进入确定结论。

在获取评论前必须对父体和子体做小样本探测。如果子体返回的评论指纹与父体高度重合，视为共享评论池：只保留一次抓取，并通过变体字段、商品详情、评论变体字段、评论/商品标题动态归属。若样本明显不同，才分别抓取子体。不得把“传入子 ASIN”当作其评论必然独立的依据，也不得用固定的尺寸、颜色或形状词表强行归属。

动态变体字段的来源和置信度必须写入结构化结果：人工补充 > 西柚变体/详情 > 卖家精灵字段 > 评论标题/正文 > 商品标题/型号推断。标题推断只能补充缺失字段，不能覆盖 MCP 原始字段；所有字段名和值都必须来自当前任务证据。

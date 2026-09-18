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

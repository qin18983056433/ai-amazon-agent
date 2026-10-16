# File Cache

Raw cache layout:

```text
cache/raw/<provider>/<asin>/
├── reviews.xlsx
├── reviews.jsonl
└── manifest.md
```

`reviews.xlsx` is the human-auditable cache. `reviews.jsonl` supports safe incremental writes and exact machine reads. `manifest.md` records source file, import time, ASIN, counts, schema version, and checksum summary.

Run state is separate:

```text
runs/<run_id>/
├── manifest.json
├── checkpoint.json
├── raw-reviews.jsonl
└── batch-plan.jsonl
```

Cache identity uses `source + source_review_id` when available, otherwise `asin + content_hash`. Raw review text is immutable within a cache generation. Write new generations instead of modifying evidence-bearing text in place.

For SellerSprite page fetching, append one compact record per successful page to `mcp-stream/<ASIN>/reviews.ndjson`. Each record must contain the requested page number, row count, and unmodified JSON payload. Write `checkpoint.json` atomically every configurable N pages (default 5) and at completion. On resume, derive the next page from the larger of the checkpoint page and the last valid NDJSON page. Never discard a valid NDJSON prefix because the latest checkpoint is behind it.

Cross-task cache identity includes provider, marketplace, ASIN, date filter, and review limit. Default TTL is 24 hours. `prefer` reuses a complete cache with zero new review requests; `refresh` explicitly bypasses it. A partial cache may resume but must not be reported as a complete cache hit.

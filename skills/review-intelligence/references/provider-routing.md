# Provider Routing

Keep provider namespaces separate and preserve source metadata.

| Data | Preferred provider | Development fallback |
|---|---|---|
| Review text and review metadata | SellerSprite MCP | User-provided XLSX/CSV |
| Existing review cache | ExistingCacheProvider | None |
| Review semantic extraction and global label consolidation | Company internal LLM | Stop and report unavailable; never fabricate |
| Keyword, ABA, traffic, rank | Xiyou MCP | `unavailable`; never synthesize |

Agent-stage enrichment files use `enrichment/关键词数据.json` and `enrichment/商品数据.json` inside the task directory. Only write these files from actual MCP responses, retain `数据来源` and data-period fields, and pass them to the summarize phase. When they are absent, output an explicit `未调用` status instead of an empty table that looks successful.

Provider failure must not be replaced with training-memory data. Never store credentials in manifests, workbooks, logs, prompts, or cache files.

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

## 评论池与变体字段判定

`review(asin)` 的返回范围必须以实测为准。对父体和每个子体各取小样本，使用评论 ID、内容哈希和日期等稳定指纹比较：

- 指纹明显不同：按子 ASIN 独立缓存和分析。
- 指纹高度重合：按共享评论池处理，避免重复计数；再用当前任务返回的动态变体字段进行唯一归属。

变体字段不是固定品类 schema。字段来源按以下顺序合并，并保留来源与置信度：人工确认、Xiyou 变体关系、Xiyou 商品详情、SellerSprite 评论中的变体/型号字段、评论标题/正文、商品标题/型号。模型可以从商品标题补齐当前任务实际出现的字段，但不得把某个产品类别的字段名或取值写死。

市场细分的目标条件只在评论分析的 market 模式生效；人工 ASIN 模式不做目标型号过滤。无论哪种模式，父 ASIN 与子 ASIN 的关系、原始字段、归属状态和排除原因都要进入审计输出，供报表证据追溯。

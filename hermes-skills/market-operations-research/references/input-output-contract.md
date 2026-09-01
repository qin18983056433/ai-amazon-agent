# Input and output contract

## Input

Accept a JSON object after the explicit instruction to execute `market-operations-research`.

```json
{
  "action": "research",
  "request_id": "mr-20260826-001",
  "product_name": "办公椅轮",
  "marketplaces": ["US", "JP"],
  "period_end": "latest",
  "keywords": {"US": ["office chair casters"], "JP": ["オフィスチェア キャスター"]},
  "category_ids": {},
  "competitor_asins": {},
  "attribute_dimensions": [],
  "exclusion_rules": [],
  "coverage_target": {"max_asins_per_market": 500, "trend_months": 24},
  "cache_policy": "reuse_first",
  "output_language": "zh-CN"
}
```

Required fields are `request_id`, `product_name`, and `marketplaces`. Default `period_end` to the latest complete month, `coverage_target.max_asins_per_market` to 500, `trend_months` to 24, `cache_policy` to `reuse_first`, and `output_language` to `zh-CN`.

Reject unsupported marketplace codes and invalid ASINs. Treat blank optional objects or arrays as absent.

## Research response

Return one JSON object with these top-level keys:

```json
{
  "schema_version": "1.0",
  "request_id": "mr-20260826-001",
  "skill": "market-operations-research",
  "status": "completed",
  "progress": {"stage": "completed", "completed_steps": 7, "total_steps": 7},
  "scope": {},
  "summary": {},
  "marketplaces": [],
  "cross_market_comparison": {},
  "attribute_spec": [],
  "conclusions": [],
  "data_quality": {},
  "evidence_index": [],
  "artifact_manifest": [],
  "warnings": [],
  "errors": [],
  "needs_input": []
}
```

### Status rules

- `completed`: all requested marketplaces have sufficient evidence.
- `partial`: at least one marketplace succeeded and at least one requested section or marketplace failed.
- `needs_input`: a user decision is required, usually category selection or missing keywords.
- `failed`: no requested marketplace produced usable evidence.

### Marketplace object

Each item in `marketplaces` must include:

```json
{
  "code": "US",
  "label": "美国站",
  "currency": "USD",
  "period": "2026-07",
  "provider": "xiyou",
  "sample_scope": "category_complete",
  "sample_count": 629,
  "market_size": {
    "unit_sales": 129486,
    "revenue": 1951704.13,
    "active_asins": 629,
    "average_price": 19.0,
    "mom": -0.341,
    "yoy": 0.006,
    "metric_ids": ["US.market.2026-07"]
  },
  "trend": [],
  "seasonality": {},
  "competition": {
    "top10_asin_sales_share": 0.317,
    "top_brands": [],
    "brand_concentration": {}
  },
  "price_bands": [],
  "rating_distribution": [],
  "review_distribution": [],
  "traffic_structure": {},
  "attribute_distribution": [],
  "top_asins": [],
  "limitations": []
}
```

Use decimal fractions for ratios. Use null for unavailable values. Include a `metric_ids` or `evidence_ids` field on every aggregate section used by a conclusion.

### Conclusion object

```json
{
  "id": "C-001",
  "dimension": "competition",
  "type": "inference",
  "confidence": "medium",
  "evidence": "US Top10 ASIN sales share is 31.7% in 2026-07.",
  "operational_meaning": "Head concentration is moderate within the observed category.",
  "risk_or_opportunity": "Share changes among leading ASINs are worth monthly monitoring.",
  "next_verification": "Verify the leading ten listings and brand ownership on Amazon.",
  "metric_ids": ["US.competition.top10_share"],
  "manual_review_required": true
}
```

Do not emit generic conclusions that cannot be traced to current-task evidence.

### Needs-input object

For ambiguous category selection, return:

```json
{
  "field": "category_ids.US",
  "reason": "Multiple plausible categories would materially change the market sample.",
  "candidates": [
    {"id": "candidate-id", "label": "Candidate category", "evidence": "matched keyword and sample titles"}
  ]
}
```

Do not create a paid category resource before this decision.

## Capability-check response

Return the same envelope keys and set `status` from the discovery result. Put the following under `summary.capabilities`:

- Exact SellerSprite MCP server and tool identifiers.
- Exact Xiyou MCP server and tool identifiers.
- Input schema and required fields for every mapped tool.
- Pagination, batching, timeout, and credit behavior when observable.
- Whether tools return category-wide or sample data.
- Whether Hermes can persist per-job cache/artifact files and the allowed root.
- Missing logical capabilities and proposed safe fallback.

Do not include credentials or make paid resource-creation calls during capability checking.

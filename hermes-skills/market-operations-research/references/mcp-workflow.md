# MCP workflow and cache protocol

## Logical capability map

At deployment, map the exact Hermes MCP tools to these logical capabilities. Tool names are environment-specific; never invent an identifier.

| Capability | Preferred evidence | Typical purpose |
|---|---|---|
| `category_search` | Xiyou | Find category candidates without creating a resource |
| `category_resource_create` | Xiyou | Create a confirmed category research resource |
| `market_trend` | Xiyou | Category monthly sales and revenue |
| `sales_ranking` | Xiyou | Active ASIN sample and competition metrics |
| `price_distribution` | Xiyou | Provider price bands and monthly structure |
| `rating_distribution` | Xiyou | Star-rating distribution |
| `review_distribution` | Xiyou | Review-count distribution |
| `seasonality` | Xiyou | Seasonal demand evidence |
| `keyword_competitors` | SellerSprite | Exact-keyword competitor sample |
| `asin_detail` | SellerSprite | Exact-ASIN listing and seller fields |
| `asin_sales_trend` | SellerSprite | Exact-ASIN or Parent-ASIN monthly trend |

If a capability is missing, omit the dependent metric and issue a warning. Do not silently replace category-wide evidence with keyword-sample evidence.

## Source selection

1. Use confirmed category-wide Xiyou results for market size, category trends, active-ASIN competition, and provider distributions.
2. Use SellerSprite exact-keyword results when category-wide evidence is unavailable, but label the scope `keyword_sample`.
3. Use SellerSprite ASIN detail/trend to enrich exact ASINs or create a clearly labeled Top-ASIN trend proxy.
4. Never add Top-ASIN sales and call the sum a complete market size.
5. Never merge different periods without showing the period for each marketplace.

## Category resolution

1. Generate localized candidate keywords from the product name and caller hints.
2. Search candidates and inspect labels plus representative titles.
3. Reject candidates dominated by accessories, bundles, replacement parts, or adjacent products outside the requested scope.
4. Auto-select only when one candidate is materially stronger and evidence is recorded.
5. Otherwise return `needs_input` with two to five candidates.

Category resource creation may consume credits. Run it only after the category is confirmed and reuse a matching existing resource where possible.

## Pagination and batching

- Respect the tool-reported maximum page size and batch limit.
- Prefer larger valid pages to repeated calls.
- Stop at the configured ASIN coverage target.
- Deduplicate across pages by normalized ASIN.
- For exact-ASIN enrichment, batch when supported; otherwise run serially or with conservative concurrency.

## Cache key and storage

Use a cache key containing provider, exact tool name, marketplace, category/resource/ASIN/keyword identifiers, period, page, page size, sort, filters, aggregation, and requested fields.

When Hermes supports filesystem artifacts, store responses under:

```text
<artifact-root>/<request-id>/cache/<provider>/<tool>/<parameter-hash>.json
```

Store metadata with normalized parameters, timestamp, tool result status, cache hit, credit cost if returned, and retry lineage. Never store credentials. Never overwrite a successful payload with a failure.

## Error handling

- Retry transient connection resets, timeouts, and 5xx responses up to two times with backoff and lower concurrency.
- Do not retry validation errors, authorization failures, invalid categories, or exhausted credits automatically.
- Preserve successful marketplace results when another marketplace fails.
- Distinguish `tool_error`, `provider_error`, `invalid_input`, `insufficient_data`, and `needs_category_confirmation`.
- A failed call means unknown data, not zero sales or zero competition.

---
name: market-operations-research
description: Run evidence-based Amazon operations market research across one or more marketplaces with SellerSprite and Xiyou MCP data. Use when Hermes must investigate an existing category or product for operational tracking, compare site-level market demand, seasonality, competition, brands, price bands, ratings, reviews, traffic, and product attributes, preserve source scope and quality limits, or return structured JSON for an internal market-research workspace. Do not use for new-product market-entry scoring, Listing generation, advertising plans, or product redesign.
---

# Market Operations Research

Produce an auditable operations-oriented category report for internal staff. Treat MCP data as evidence, keep category-wide data separate from keyword samples, and return strict JSON that the application can validate and render.

## Load the contracts

- Read [references/input-output-contract.md](references/input-output-contract.md) before validating a request or returning a response.
- Read [references/mcp-workflow.md](references/mcp-workflow.md) before discovering or calling SellerSprite or Xiyou MCP tools.
- Read [references/analysis-methodology.md](references/analysis-methodology.md) before calculating metrics, inferring attributes, comparing marketplaces, or writing conclusions.

## Choose the action

- For `action: "capability_check"`, discover MCP tools, map their exact names and schemas to the logical capabilities in the MCP workflow, verify filesystem/artifact support, and return without running a paid market analysis.
- For `action: "research"`, run the full workflow below.
- If `action` is absent, use `research`.

## Run the research workflow

### 1. Validate and normalize scope

1. Require `request_id`, `product_name`, and at least one marketplace.
2. Normalize marketplace codes to `US`, `JP`, `UK`, `DE`, `FR`, `IT`, `ES`, or `CA`; retain the local currency for every site.
3. Treat `keywords`, `category_ids`, `competitor_asins`, `attribute_dimensions`, and `exclusion_rules` as optional hints, never as verified facts.
4. Reject requests that seek market-entry scoring, Listing, advertising, budget, or product-redesign output. Direct new-product access analysis to the separate `market-analysis` skill.

### 2. Resolve data sources and category scope

1. Reuse exact cached evidence before calling MCP.
2. Prefer category-wide Xiyou data when a confirmed category resource is available.
3. Use SellerSprite exact-keyword or ASIN data when category-wide data is unavailable or when detail enrichment is required.
4. Search category candidates before creating a paid resource. If multiple plausible categories would materially change the sample, return `needs_input` with candidates instead of guessing or spending credits.
5. Record provider, tool, normalized parameters, period, sample scope, pagination, cache state, credit cost when exposed, and retry lineage for every call.
6. Never overwrite successful evidence with a failed retry.

### 3. Collect only necessary evidence

Collect, where supported:

- Monthly category sales and revenue trends.
- Active ASIN rankings with price, sales, revenue, brand, rating, review count, listing date, traffic, and variation data.
- Brand, price, rating, and review distributions.
- Exact-keyword competitor samples and exact-ASIN sales trends for sample-based sites.
- Seller, fulfillment, Parent ASIN, and listing detail only when needed for the requested analysis.

Batch within provider limits. Fetch additional pages only until the configured coverage target is met. Retry transient transport failures with reduced concurrency; do not turn tool failures into zero-valued business facts.

### 4. Normalize and qualify the sample

1. Join only by exact ASIN.
2. Deduplicate normalized ASINs and retain exclusion reasons.
3. Apply product relevance and exclusion rules before aggregation. Never copy an exclusion rule from a different product.
4. Mark each marketplace as `category_complete`, `category_partial`, `keyword_sample`, or `asin_sample`.
5. Keep missing numeric values as null. Valid zero remains zero.
6. Never aggregate revenue across currencies unless the caller supplied an explicit exchange-rate method; the default is no conversion.

### 5. Discover and extract product attributes

1. Use caller-provided attribute dimensions when present.
2. Otherwise infer five to eight commercially meaningful dimensions from the current sample titles and features.
3. Build a task-local extraction specification with dimension, synonyms, accepted units, normalization rules, examples, and `unrecognized` handling.
4. Test the specification on head, mid-tail, and multilingual samples before full extraction.
5. Report recognition coverage by dimension. Do not present a low-coverage dimension as a market preference.
6. Label title/feature-derived attributes as inferred and require listing-page verification for operational decisions.

### 6. Calculate metrics and interpret evidence

Calculate the metrics required by the analysis methodology. Separate facts from inferences. Every conclusion must cite metric or evidence IDs and include operational meaning, risk or opportunity, and the next verification step.

For cross-market comparisons:

- Compare growth rates, concentration, shares, and within-site structures.
- Do not compare raw revenue across different currencies.
- Do not present keyword-sample totals as full category size.
- Do not present a Top-ASIN trend proxy as a category trend.

### 7. Return and validate

1. Return one JSON object only, without Markdown fences or commentary.
2. Keep raw MCP payloads out of the chat response; reference them through the evidence/artifact manifest when filesystem persistence is supported.
3. Include partial results and explicit warnings when one marketplace fails but others succeed.
4. Run `scripts/validate_response.py` against the final JSON when local execution is available.
5. Set `status` to `completed`, `partial`, `needs_input`, or `failed` according to the output contract.

## Guardrails

- Never expose API keys, tokens, cookies, gateway URLs, or authentication headers.
- Never fabricate missing sales, revenue, category coverage, credit costs, dates, or tool success.
- Never make paid resource-creation calls while category identity is ambiguous.
- Never reuse product-specific attribute or exclusion rules without validating them against the current product.
- Never describe correlation as causation.
- Keep operational recommendations limited to monitoring, assortment observation, pricing-position observation, and manual verification; do not generate Listing, advertising, sourcing, or redesign prescriptions.

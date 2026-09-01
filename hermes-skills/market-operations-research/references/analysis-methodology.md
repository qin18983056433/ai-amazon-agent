# Operations research methodology

## Normalized ASIN fields

Retain where available: marketplace, ASIN, Parent ASIN, brand, title, price, currency, monthly sales, monthly revenue, star rating, review count, listing date, available days, sales MoM, sales YoY, organic traffic share, advertising traffic share, variation count, seller, fulfillment, source, period, and sample scope.

Normalize blank text to null except brand, which may display as `Unknown`. Preserve valid zero. Mark estimates explicitly.

## Core metrics

For each marketplace calculate, when supported:

- Current-period sales, revenue, active ASINs, average or weighted-average price, MoM, and YoY.
- Monthly sales and revenue trend with source scope.
- Seasonal peak/trough periods and year-over-year pattern, only when sufficient months exist.
- Top 1/3/5/10 ASIN sales shares and Top 1/3/5/10 brand sales shares.
- Top brands with ASIN count, sales, revenue, share, average price, average rating, and review count.
- Price-band ASIN count, sales, revenue, and sales share.
- Rating and review-count distributions.
- Organic and advertising traffic structure only when provider fields are present.
- Attribute-value ASIN count, sales, revenue, share, average price, and recognition coverage.
- Large specification-segment sales and share using an auditable combination such as length × shape, plus detailed length × shape × diameter × quantity combinations.
- Company-brand sales/share overall and inside every large specification segment.

Use the provider's price bands when valid. Otherwise use documented quantiles within that marketplace and mark them `generated`. Do not reuse numeric price boundaries across currencies or sites.

## Attribute discovery

Infer dimensions only from current-task evidence. Prefer concrete purchase attributes such as size, quantity, material, shape, compatibility, function, color, specification, or included accessories.

For every dimension record:

- Canonical name.
- Multilingual synonyms.
- Accepted units and conversions.
- Extraction source: title, feature, or structured field.
- Normalization examples.
- Unrecognized rule.
- Recognition coverage.

Test rules against at least head, middle, and tail samples. When recognition coverage is below 50%, display the distribution as exploratory and do not state a dominant market preference. Never interpret `unrecognized` as a real product attribute.

## Relevance filtering

Create task-local inclusion and exclusion rules from the requested product definition and observed sample. Record each excluded ASIN and reason. Typical exclusions may include accessories-only listings, bundles dominated by another product, incompatible product types, or obvious keyword false positives, but apply them only when current evidence supports them.

## Evidence and conclusions

Give every important aggregate a stable metric ID such as `US.market.2026-07`, `US.competition.top10_share`, or `JP.attribute.material`.

Each conclusion must follow:

1. Current-task data evidence.
2. Operational meaning.
3. Risk or opportunity.
4. Next verification step.

Label direct measurements as `fact` and interpretations as `inference`. Use cautious wording for sample-based data. Never assert causation from correlation.

## Report priority and actions

Put these sections before general market trend, brand, and price analysis:

1. Applicable company brands and overall sample share.
2. The largest current-task specification segments and their market shares.
3. Company ASIN count, sales, and share inside each large segment.
4. An action recommendation for each important segment.

Use these decision rules:

- If the company has an existing SKU but low share, recommend operations diagnosis first: stock continuity, price position, Review/rating base, main-image/detail conversion, promotion, and variation traffic. Do not automatically recommend a new SKU.
- If a large segment has no company SKU, recommend a product-validation project covering supply chain, cost, target price, patents, manufacturability, and exact specification confirmation. Do not describe it as an automatic launch decision.
- If company share is already material, recommend defending availability and price stability, then add a SKU only when a verified diameter/quantity gap remains.
- If any segment-defining value is `AI图片识别，待复核`, do not make a new-product recommendation until a human confirms the exact ASIN/variation and specification.

Use a prominent warning near the report title for third-party sample scope, AI-image uncertainty, incomplete periods, and any recommendation blocked by missing evidence.

## Cross-market rules

- Compare percentage growth, concentration, price-band structure, ratings, reviews, and attribute shares within their site context.
- Show local currency and period beside every monetary number.
- Never sum or rank raw revenue across currencies without an explicit exchange-rate method.
- Clearly separate complete category data from keyword or Top-ASIN proxies.
- Avoid ranking growth when periods or data scopes are not comparable.

## Data-quality requirements

Report:

- Provider/tool coverage by marketplace.
- Period and sample scope.
- Raw, included, excluded, and deduplicated counts.
- Missing-field rates.
- Attribute recognition rates.
- Pagination completeness.
- Cache hits, new calls, failed calls, and credits when exposed.
- Exact limitations that affect each conclusion.

Do not reuse hard-coded caveats from another product. Generate limitations from the current task's actual evidence and failures.

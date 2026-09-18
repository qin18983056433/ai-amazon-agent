# Performance and Analysis Modes

Dataset tiers describe size only:

- T0: ≤200 reviews per ASIN
- T1: 201–500
- T2: 501–1000
- T3: 1001–3000
- T4: >3000

FULL includes every valid deduplicated review. FAST may use disclosed stratified sampling. INCREMENTAL reuses only records whose content hash and analysis versions remain valid.

The batch planner enforces both `max_batch_tokens` and `max_reviews_per_batch`. Token estimates are conservative planning estimates until the internal model tokenizer is available. Reserve output capacity separately; do not fill the full context window with inputs.

Do not claim a runtime SLA before benchmarking the company model. Benchmark batch sizes 25/50/75/100 and concurrency 2/4/8 on an approved dataset, recording throughput, failures, JSON validity, evidence pass rate, completeness, and quality.

The file executor provides bounded worker concurrency and cooperative elapsed-time checks. The concrete LLM Provider must also enforce request timeout in its HTTP/SDK client because Python threads cannot safely terminate an in-flight model request.

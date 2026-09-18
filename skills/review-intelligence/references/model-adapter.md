# Company Model Adapter

The model interface is deliberately split into two layers:

- `InternalLLMProvider`: builds compact batch requests and validates structured review extraction.
- `ModelTransport`: sends a request using the company's actual HTTP API, SDK, or local inference runtime.

`OllamaChatTransport` is the confirmed development transport. `OpenAICompatibleTransport` remains optional for a future confirmed OpenAI-compatible endpoint.

Copy `config/development.example.json` to the git-ignored `config/development.json` and set the deployment-specific Ollama URL, model ID and version. Never commit an internal host, credential or model access token. Planning commands never call the model.

Confirmed development configuration:

- endpoint: `/api/chat`;
- model ID: `qwen3.8:27b`;
- model version: full digest stored in the development config;
- context window: 262144;
- structured JSON: supported using Ollama `format: json`;
- authentication: none observed on the trusted LAN endpoint;
- conservative defaults: concurrency 1, timeout 120 seconds.

Tokenizer parity and production concurrency remain to be benchmarked before large live runs.

Credentials may exist in process memory or an approved secret channel only. Never write them to prompts, logs, manifests, checkpoints, workbooks, or cache files.

Expected structured output:

```json
{
  "reviews": [
    {
      "asin": "B000000001",
      "content_hash": "...",
      "items": [
        {
          "type": "scenario",
          "raw_label": "use for camping",
          "evidence_quote": "used it on our camping trip"
        }
      ]
    }
  ]
}
```

Every input review must appear exactly once. Item type must be one of persona, scenario, pain_point, selling_point, unmet_need. Evidence must occur in the same original review after whitespace normalization. Missing conclusions use an empty `items` array; never omit the review.

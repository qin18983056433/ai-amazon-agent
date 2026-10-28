from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import zipfile
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from review_intelligence.files import read_json  # noqa: E402
from review_intelligence.analytics import write_report_payload  # noqa: E402
from review_intelligence.executor import BatchExecutor  # noqa: E402
from review_intelligence.internal_llm import InternalLLMProvider, OllamaChatTransport, OpenAICompatibleTransport  # noqa: E402
from review_intelligence.modes import AnalysisIdentity  # noqa: E402
from review_intelligence.pipeline import prepare_run  # noqa: E402
from review_intelligence.providers import FakeLLMProvider  # noqa: E402


def _bridge(node: Path, node_modules: Path, *args: str) -> None:
    command = [str(node), str(ROOT / "scripts" / "xlsx_bridge.mjs"), *args, "--node-modules", str(node_modules)]
    completed = subprocess.run(
        command, check=False, capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    if completed.returncode != 0:
        # artifact-tool can finish exporting a valid workbook and then return a
        # non-zero status while spilling oversized diagnostics to
        # `<workbook>.inspect.ndjson`.  Do not turn that telemetry failure into
        # a failed review job when the requested XLSX is present and healthy.
        arguments = dict(zip(args[::2], args[1::2]))
        output_path = Path(arguments.get("--output", ""))
        if arguments.get("--action") == "write" and output_path.is_file():
            try:
                with zipfile.ZipFile(output_path) as archive:
                    if archive.testzip() is None and "xl/workbook.xml" in archive.namelist():
                        return
            except (OSError, zipfile.BadZipFile):
                pass
        raise RuntimeError((completed.stderr or completed.stdout or "XLSX bridge failed")[:2000])


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare Amazon review files for the review-intelligence skill")
    sub = parser.add_subparsers(dest="command", required=True)
    plan = sub.add_parser("plan")
    plan.add_argument("--input", action="append", required=True)
    plan.add_argument("--asin", action="append", default=[])
    plan.add_argument("--workspace", required=True)
    plan.add_argument("--max-batch-tokens", type=int, default=12000)
    plan.add_argument("--max-reviews-per-batch", type=int, default=50)
    plan.add_argument("--mode", choices=["FULL", "FAST", "INCREMENTAL"], default="FULL")
    plan.add_argument("--fast-max-reviews-per-asin", type=int, default=200)
    plan.add_argument("--max-reviews-per-asin", type=int)
    plan.add_argument("--time-window", choices=["30d", "3m", "6m", "12m", "18m", "24m", "36m", "custom", "all"], default="12m")
    plan.add_argument("--start-date")
    plan.add_argument("--end-date")
    plan.add_argument("--exclude-missing-dates", action="store_true")
    plan.add_argument("--analysis-index")
    plan.add_argument(
        "--variant-conditions",
        help="细分市场目标变体条件文件（市场调研导入时由后端写出）；不传则不做细分条件过滤",
    )
    plan.add_argument("--model-id", default="unconfigured")
    plan.add_argument("--model-version", default="unconfigured")
    plan.add_argument("--prompt-version", default="unconfigured")
    plan.add_argument("--taxonomy-version", default="unconfigured")
    plan.add_argument("--node", default=os.environ.get("CODEX_NODE", "node"))
    plan.add_argument("--node-modules", default=os.environ.get("ARTIFACT_TOOL_NODE_MODULES"))
    fake = sub.add_parser("execute-fake")
    fake.add_argument("--run-dir", required=True)
    fake.add_argument("--concurrency", type=int, default=4)
    fake.add_argument("--timeout-seconds", type=float, default=30.0)
    fake.add_argument("--max-attempts", type=int, default=3)
    fake.add_argument("--prompt-version", default="fake-prompt-v1")
    fake.add_argument(
        "--temporary-failure",
        action="append",
        default=[],
        help="batch_id=count; test-only transient failures",
    )
    fake.add_argument("--permanent-failure", action="append", default=[])
    local = sub.add_parser("execute-local", help="Execute a planned run through a confirmed Ollama endpoint")
    local.add_argument("--run-dir", required=True)
    local.add_argument("--endpoint", required=True)
    local.add_argument("--model-id", required=True)
    local.add_argument("--model-version", required=True)
    local.add_argument("--prompt-version", default="extract-v8")
    local.add_argument("--concurrency", type=int, default=1)
    local.add_argument("--timeout-seconds", type=float, default=120.0)
    local.add_argument("--max-attempts", type=int, default=2)
    local.add_argument("--max-output-tokens", type=int, default=12000)
    local.add_argument("--max-output-tokens-cap", type=int, default=24000)
    local.add_argument("--transport", choices=["ollama", "openai-compatible"], default="ollama")
    local.add_argument("--api-key-env", default="")
    local.add_argument("--reasoning-effort", choices=["", "low", "medium", "high"], default="")
    local.add_argument("--allow-mixed-model-resume", action="store_true")
    summary = sub.add_parser("summarize", help="Normalize completed batch outputs and build a Chinese report payload")
    summary.add_argument("--run-dir", action="append", required=True)
    summary.add_argument("--product-asin", required=True)
    summary.add_argument("--product-member-asin", action="append", default=[])
    summary.add_argument("--competitor-asin", action="append", default=[])
    summary.add_argument("--taxonomy", default=str(ROOT / "config" / "taxonomy.zh-CN.json"))
    summary.add_argument("--keyword-data")
    summary.add_argument("--product-data")
    summary.add_argument("--sales-data")
    summary.add_argument("--label-map")
    summary.add_argument("--output", required=True)
    args = parser.parse_args()

    if args.command == "execute-fake":
        temporary: dict[str, int] = {}
        for value in args.temporary_failure:
            batch_id, separator, count = value.rpartition("=")
            if not separator or not batch_id:
                parser.error("--temporary-failure must be batch_id=count")
            temporary[batch_id] = int(count)
        provider = FakeLLMProvider(
            temporary_failures=temporary,
            permanent_failures=set(args.permanent_failure),
        )
        result = BatchExecutor(
            provider,
            concurrency=args.concurrency,
            timeout_seconds=args.timeout_seconds,
            max_attempts=args.max_attempts,
            base_backoff_seconds=0.0,
        ).execute(args.run_dir, prompt_version=args.prompt_version)
        print(json.dumps(asdict(result), ensure_ascii=False, indent=2))
        return 0 if result.failed_batches == 0 else 2

    if args.command == "execute-local":
        if args.transport == "openai-compatible":
            api_key = os.environ.get(args.api_key_env, "") if args.api_key_env else ""
            if not api_key:
                parser.error("openai-compatible transport requires configured API key environment variable")
            transport = OpenAICompatibleTransport(args.endpoint, api_key=api_key)
        else:
            transport = OllamaChatTransport(args.endpoint)
        provider = InternalLLMProvider(
            transport=transport,
            model_id=args.model_id,
            model_version=args.model_version,
            prompt_version=args.prompt_version,
            max_output_tokens=args.max_output_tokens,
            max_output_tokens_cap=args.max_output_tokens_cap,
            reasoning_effort=args.reasoning_effort,
            # DeepSeek accepts the thinking field to disable reasoning;
            # GPT-compatible relays reject it, so only DeepSeek gets it.
            accepts_thinking_param=args.model_id.lower().startswith("deepseek"),
        )
        result = BatchExecutor(
            provider,
            concurrency=args.concurrency,
            timeout_seconds=args.timeout_seconds,
            max_attempts=args.max_attempts,
        ).execute(args.run_dir, allow_mixed_model_resume=args.allow_mixed_model_resume)
        print(json.dumps(asdict(result), ensure_ascii=False, indent=2))
        return 0 if result.failed_batches == 0 else 2

    if args.command == "summarize":
        keyword_data = read_json(Path(args.keyword_data)) if args.keyword_data else None
        product_data = read_json(Path(args.product_data)) if args.product_data else None
        sales_data = read_json(Path(args.sales_data)) if args.sales_data else None
        payload = write_report_payload(
            args.output,
            run_dirs=args.run_dir,
            taxonomy_path=args.taxonomy,
            product_asin=args.product_asin,
            product_member_asins=args.product_member_asin,
            competitor_asins=args.competitor_asin,
            keyword_data=keyword_data,
            product_data=product_data,
            sales_data=sales_data,
            label_map_path=args.label_map,
        )
        print(json.dumps({"output": args.output, "labels": len(payload["aggregates"]), "evidence": len(payload["evidence"])}, ensure_ascii=False, indent=2))
        return 0

    inputs = [Path(value).resolve() for value in args.input]
    if args.asin and len(args.asin) != len(inputs):
        parser.error("--asin count must match --input count")
    sources = [(path, args.asin[index] if args.asin else None) for index, path in enumerate(inputs)]
    node = Path(args.node)
    node_modules = Path(args.node_modules) if args.node_modules else None
    if any(path.suffix.lower() == ".xlsx" for path in inputs) and node_modules is None:
        parser.error("XLSX input requires --node-modules from load_workspace_dependencies")

    def xlsx_reader(path: Path):
        assert node_modules is not None
        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "rows.json"
            _bridge(node, node_modules, "--action", "extract", "--input", str(path), "--output", str(output))
            return read_json(output)

    def xlsx_writer(path: Path, raw, batches, *, manifest=None, cache_only=False):
        if node_modules is None:
            raise RuntimeError("XLSX output requires --node-modules")
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"raw": raw, "batches": batches, "manifest": manifest or {}, "cacheOnly": cache_only}
        with tempfile.TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "payload.json"
            source.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            preview_args = []
            if not cache_only:
                preview_args = ["--preview", str(path.with_suffix(".png"))]
            _bridge(node, node_modules, "--action", "write", "--input", str(source), "--output", str(path), *preview_args)

    manifest = prepare_run(
        sources,
        workspace=Path(args.workspace).resolve(),
        max_batch_tokens=args.max_batch_tokens,
        max_reviews_per_batch=args.max_reviews_per_batch,
        xlsx_reader=xlsx_reader,
        xlsx_writer=xlsx_writer,
        analysis_mode=args.mode,
        fast_max_reviews_per_asin=args.fast_max_reviews_per_asin,
        max_reviews_per_asin=args.max_reviews_per_asin,
        analysis_index_path=args.analysis_index,
        analysis_identity=AnalysisIdentity(
            schema_version="review-file-v1",
            prompt_version=args.prompt_version,
            model_id=args.model_id,
            model_version=args.model_version,
            taxonomy_version=args.taxonomy_version,
        ),
        time_window=args.time_window,
        start_date=args.start_date,
        end_date=args.end_date,
        include_missing_dates=not args.exclude_missing_dates,
        variant_conditions_path=args.variant_conditions,
    )
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

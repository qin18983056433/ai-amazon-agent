from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from dataclasses import fields
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from review_intelligence.analytics import aggregate_insights  # noqa: E402
from review_intelligence.batching import build_batches  # noqa: E402
from review_intelligence.contracts import ReviewRecord  # noqa: E402
from review_intelligence.files import read_json, read_jsonl, write_json  # noqa: E402


def quality_metrics(run_dir: Path, analysis_path: Path) -> dict:
    manifest = read_json(run_dir / "manifest.json")
    checkpoint = read_json(run_dir / "checkpoint.json")
    analysis = read_json(analysis_path)
    evidence = analysis.get("evidence", [])
    reviewed = read_jsonl(run_dir / "raw-reviews.jsonl")
    analyzed_hashes = {row["content_hash"] for row in evidence}
    completed_batches = sum(
        1 for row in checkpoint.get("batches", {}).values()
        if isinstance(row, dict) and row.get("status") == "completed"
    )
    return {
        "模型": manifest.get("execution_provider"),
        "评论数": len(reviewed),
        "批次数": manifest.get("batch_count", 0),
        "完成批次": completed_batches,
        "失败批次": manifest.get("failed_batches", 0),
        "结构覆盖率": manifest.get("coverage", 0),
        "有提取结果评论占比": round(len(analyzed_hashes) / len(reviewed), 6) if reviewed else 0,
        "证据数量": len(evidence),
        "同源证据通过率": round(sum(row.get("validation_status") == "同源证据已验证" for row in evidence) / len(evidence), 6) if evidence else 0,
        "归一标签数": len(analysis.get("aggregates", [])),
        "自动生成未入规则库标签数": sum(row.get("normalization_status") == "auto_generated_unregistered" for row in analysis.get("aggregates", [])),
        "人工金标准准确率": None,
        "人工金标准说明": "未提供人工标注集，禁止声称语义准确率",
    }


def scale_metrics(run_dir: Path, sizes: list[int]) -> list[dict]:
    allowed = {item.name for item in fields(ReviewRecord)}
    base = [ReviewRecord(**{key: value for key, value in row.items() if key in allowed}) for row in read_jsonl(run_dir / "raw-reviews.jsonl")]
    if not base:
        raise ValueError("benchmark run has no reviews")
    results = []
    for size in sizes:
        reviews = []
        for index in range(size):
            source = base[index % len(base)]
            values = {field: getattr(source, field) for field in allowed}
            values["content_hash"] = hashlib.sha256(f"{source.content_hash}:{index}".encode()).hexdigest()
            values["source_row"] = index + 2
            reviews.append(ReviewRecord(**values))
        started = time.perf_counter()
        batches = build_batches(reviews, max_batch_tokens=12000, max_reviews_per_batch=50)
        plan_seconds = time.perf_counter() - started
        synthetic_evidence = [
            {"asin": row.asin, "type": "scenario", "type_zh": "场景", "canonical_en": "benchmark", "canonical_zh": "基准场景", "content_hash": row.content_hash, "evidence_quote": row.review_content[:30], "normalization_status": "taxonomy_match"}
            for row in reviews
        ]
        started = time.perf_counter()
        aggregates = aggregate_insights(synthetic_evidence, {asin: sum(r.asin == asin for r in reviews) for asin in {r.asin for r in reviews}})
        aggregate_seconds = time.perf_counter() - started
        results.append({
            "评论数": size, "批次数": len(batches),
            "规划耗时秒": round(plan_seconds, 6), "聚合耗时秒": round(aggregate_seconds, 6),
            "规划吞吐条每秒": round(size / plan_seconds, 1) if plan_seconds else None,
            "聚合吞吐条每秒": round(size / aggregate_seconds, 1) if aggregate_seconds else None,
            "聚合结果数": len(aggregates), "调用模型": False,
        })
    return results


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--analysis", required=True)
    parser.add_argument("--output-json", required=True)
    parser.add_argument("--output-md", required=True)
    parser.add_argument("--sizes", default="200,1000,3000")
    args = parser.parse_args()
    sizes = [int(value) for value in args.sizes.split(",") if value.strip()]
    result = {
        "评测时间": "2026-08-28",
        "质量评测": quality_metrics(Path(args.run_dir), Path(args.analysis)),
        "规模评测": scale_metrics(Path(args.run_dir), sizes),
        "结论边界": [
            "真实模型质量仅覆盖当前公开样例评论",
            "规模评测不调用模型，只验证文件型批次规划与聚合",
            "没有人工金标准，语义准确率未评测",
        ],
    }
    write_json(Path(args.output_json), result)
    q = result["质量评测"]
    lines = [
        "# 评论分析质量与规模基准报告", "", "## 真实模型质量", "",
        f"- 评论数：{q['评论数']}", f"- 批次：{q['完成批次']}/{q['批次数']} 完成，失败 {q['失败批次']}",
        f"- 结构覆盖率：{q['结构覆盖率']:.1%}", f"- 有提取结果评论占比：{q['有提取结果评论占比']:.1%}",
        f"- 同源证据通过率：{q['同源证据通过率']:.1%}", f"- 归一标签：{q['归一标签数']}，未映射 {q['未映射标签数']}",
        "- 语义准确率：未评测（缺少人工金标准）", "", "## 文件型规模基准（不调用模型）", "",
        "| 评论数 | 批次数 | 规划耗时(秒) | 聚合耗时(秒) | 规划吞吐(条/秒) | 聚合吞吐(条/秒) |", "|---:|---:|---:|---:|---:|---:|",
    ]
    for row in result["规模评测"]:
        lines.append(f"| {row['评论数']} | {row['批次数']} | {row['规划耗时秒']} | {row['聚合耗时秒']} | {row['规划吞吐条每秒']} | {row['聚合吞吐条每秒']} |")
    lines += ["", "## 风险提示", "", *[f"- {item}" for item in result["结论边界"]]]
    Path(args.output_md).parent.mkdir(parents=True, exist_ok=True)
    Path(args.output_md).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

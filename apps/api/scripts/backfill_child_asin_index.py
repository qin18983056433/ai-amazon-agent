"""为历史父体数据补建"子 ASIN 索引"，不重新下载评论。

背景：评论是按父体 ASIN 入库的，之后以子 ASIN 为输入准备时按子 ASIN 查库查不到 →
又走一次 MCP 抓取（重复消耗额度）。本脚本把历史任务里**已经算好的归属结果**
（enrichment/子体归属数据.json 的「输出文件」= 每个子体一份的评论 CSV）按子 ASIN 再记一份索引。
指纹与去重完全复用入库逻辑，重复的只计数不重写；不改数据表结构。

用法：
    python scripts/backfill_child_asin_index.py                # 全量历史任务
    python scripts/backfill_child_asin_index.py --dry-run      # 只统计不写
    python scripts/backfill_child_asin_index.py --job <job_id> # 只处理某个任务
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.rag_session import SessionLocal  # noqa: E402
from app.services.review_rag.bridge import ingest_attributed_child_rows  # noqa: E402


def job_dirs(root: Path) -> list[Path]:
    return sorted([p for p in root.iterdir() if p.is_dir()], key=lambda p: p.name)


def routed_rows(job: Path) -> tuple[list[dict[str, str]], list[str]]:
    payload_path = job / "enrichment" / "子体归属数据.json"
    if not payload_path.is_file():
        return [], []
    try:
        payload = json.loads(payload_path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return [], []
    files = [str(value) for value in payload.get("输出文件", []) if Path(value).is_file()]
    rows: list[dict[str, str]] = []
    used: list[str] = []
    for value in files:
        path = Path(value)
        with path.open("r", newline="", encoding="utf-8-sig") as stream:
            rows.extend(list(csv.DictReader(stream)))
        used.append(path.name)
    return rows, used


def main() -> int:
    parser = argparse.ArgumentParser(description="为历史归属结果补建子 ASIN 索引（不重新抓取）")
    parser.add_argument("--root", default=str(Path.home() / "Documents/Codex/review-intelligence-data/jobs"))
    parser.add_argument("--job", default="")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    root = Path(args.root)
    if not root.is_dir():
        print(f"任务目录不存在：{root}")
        return 1
    targets = [root / args.job] if args.job else job_dirs(root)
    total_rows = total_children = 0
    written = 0
    db = None if args.dry_run else SessionLocal()
    try:
        for job in targets:
            if not job.is_dir():
                continue
            rows, used = routed_rows(job)
            if not rows:
                continue
            children = sorted({str(row.get("ASIN") or "").upper() for row in rows if row.get("ASIN")})
            total_rows += len(rows)
            total_children += len(children)
            if args.dry_run:
                print(f"[dry-run] {job.name[:12]} 归属行 {len(rows)} | 子体 {len(children)} | 文件 {len(used)}")
                continue
            parent = next(
                (str(row.get("父体ASIN") or "").strip().upper() for row in rows if str(row.get("父体ASIN") or "").strip()),
                "",
            )
            stats = ingest_attributed_child_rows(db, rows, parent_asin=parent)
            written += 1
            print(f"{job.name[:12]} 归属行 {len(rows)} | 子体 {len(children)} | 新写入 {stats.get('inserted_count')} 重复 {stats.get('duplicate_count')}")
        if not args.dry_run and db is not None:
            db.close()
    finally:
        if not args.dry_run and db is not None:
            try:
                db.close()
            except Exception:  # noqa: BLE001
                pass
    print(f"\n汇总：任务 {written if not args.dry_run else 0} 个已补索引 | 归属行 {total_rows} | 涉及子体 {total_children}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

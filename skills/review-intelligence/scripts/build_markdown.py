from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from review_intelligence.reporting import write_markdown  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="生成完整中文评论分析经营汇报")
    parser.add_argument("--input", required=True, help="评论分析结构化结果 JSON")
    parser.add_argument("--output", required=True, help="输出 Markdown 文件")
    args = parser.parse_args()
    payload = json.loads(Path(args.input).read_text(encoding="utf-8"))
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    write_markdown(args.output, payload)
    print(json.dumps({"output": args.output, "bytes": Path(args.output).stat().st_size}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from review_intelligence.variant_routing import route_parent_csvs  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Route parent-ASIN review rows to one child ASIN")
    parser.add_argument("--parent-input", action="append", required=True, help="PARENT_ASIN=csv_path")
    parser.add_argument("--relations", required=True)
    parser.add_argument("--products", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    parent_files = {}
    for value in args.parent_input:
        parent, separator, filename = value.partition("=")
        if not separator:
            parser.error("--parent-input must be PARENT_ASIN=csv_path")
        parent_files[parent.upper()] = Path(filename)
    relations = json.loads(Path(args.relations).read_text(encoding="utf-8"))
    products = json.loads(Path(args.products).read_text(encoding="utf-8"))
    result = route_parent_csvs(parent_files, relations.get("groups", {}), products, Path(args.output_dir))
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

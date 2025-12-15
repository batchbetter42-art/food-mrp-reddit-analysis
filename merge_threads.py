#!/usr/bin/env python3
"""
Merge all thread JSON files from a dump run into a single JSONL file.

Each line in the output contains one complete thread:
  {"submission": {...}, "comments": [...]}
"""

import argparse
import json
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Merge thread JSON files into a single JSONL file."
    )
    parser.add_argument(
        "--run-dir",
        required=True,
        help="Path to run directory, e.g. out/InventoryManagement_20241215T120000Z",
    )
    parser.add_argument(
        "--out",
        required=True,
        help="Output JSONL file path",
    )
    args = parser.parse_args()

    run_dir = Path(args.run_dir)
    threads_dir = run_dir / "threads"
    out_path = Path(args.out)

    if not threads_dir.exists():
        print(f"Error: threads directory not found: {threads_dir}")
        return 1

    thread_files = sorted(threads_dir.glob("*.json"))
    if not thread_files:
        print(f"Error: no JSON files found in {threads_dir}")
        return 1

    count = 0
    with out_path.open("w", encoding="utf-8") as out_f:
        for fp in thread_files:
            obj = json.loads(fp.read_text(encoding="utf-8"))
            out_f.write(json.dumps(obj, ensure_ascii=False) + "\n")
            count += 1

    print(f"Wrote {count} threads to {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Copy data/bill_merges.tsv into pipeline.bill_merge_answers, one time. No model call. A second run adds no row.

    set -a && source .env && set +a
    python3 scripts/import_bill_merges.py --dry-run
    python3 scripts/import_bill_merges.py
"""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sqlalchemy import text  # noqa: E402

from db import get_engine  # noqa: E402
from scripts.merge_bills import add_merges  # noqa: E402

FILE = "data/bill_merges.tsv"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    with (ROOT / FILE).open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    print(f"{len(rows)} rows in {FILE}.", flush=True)
    if args.dry_run:
        return
    with get_engine().begin() as conn:
        have = conn.execute(text("SELECT count(*) FROM pipeline.bill_merge_answers WHERE imported_from = :f"),
                            {"f": FILE}).scalar()
        if have:
            print(f"Already imported: {have} rows. Nothing added.")
            return
        add_merges(conn, rows, FILE)
    print(f"Added {len(rows)} rows.")


if __name__ == "__main__":
    main()

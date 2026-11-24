#!/usr/bin/env python3
"""Copy the eight files of data/party_history/ one time into the tables of db/init/21-party-sources.sql.

Each file goes to one table, in file order, with imported_from set to the file name. An empty value becomes NULL.
A table that has rows already is not changed. --dry-run reads and counts the files and writes nothing.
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

DATA = ROOT / "data" / "party_history"
FILES = {
    "party_codes": "party_codes.tsv",
    "state_names": "state_names.tsv",
    "party_colours": "party_colours.tsv",
    "party_manual": "manual.tsv",
    "party_events": "party_events.tsv",
    "party_changes": "party_changes.tsv",
    "non_member_parties": "non_member_parties.tsv",
    "manual_states": "manual_states.tsv",
}


def read(name: str) -> tuple[list[str], list[dict]]:
    with open(DATA / name, encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f, delimiter="\t")
        rows = [{k: (v if v != "" else None) for k, v in r.items()} for r in reader]
        return list(reader.fieldnames), rows


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    with get_engine().begin() as conn:
        for table, name in FILES.items():
            columns, rows = read(name)
            have = conn.execute(text(f"SELECT count(*) FROM pipeline.{table}")).scalar()
            if have:
                print(f"{table}: {have} rows already, not changed")
                continue
            if not args.dry_run:
                cols = ", ".join(columns)
                values = ", ".join(f":{c}" for c in columns)
                conn.execute(text(f"INSERT INTO pipeline.{table} ({cols}, imported_from) VALUES ({values}, :src)"),
                             [dict(r, src=f"data/party_history/{name}") for r in rows])
            print(f"{table}: {len(rows)} rows from {name}")
    print("DRY RUN: nothing written." if args.dry_run else "Stored.")


if __name__ == "__main__":
    main()

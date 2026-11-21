#!/usr/bin/env python3
"""Copy the three files of the manual review of the added people into the database, one time. No model call.

  data/people_added.tsv        the people to add            -> pipeline.added_people
  data/rajya_sabha_links.tsv   the Rajya Sabha links         -> pipeline.rajya_sabha_links
  data/people_added_seats.tsv  the seats from Wikipedia      -> pipeline.added_people_seats

A second run adds no row.

    set -a && source .env && set +a
    python3 scripts/import_added_people.py --dry-run
    python3 scripts/import_added_people.py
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

PEOPLE = "data/people_added.tsv"
LINKS = "data/rajya_sabha_links.tsv"
SEATS = "data/people_added_seats.tsv"


def read(path: str) -> list[dict]:
    with (ROOT / path).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f, delimiter="\t"))


def number(value: str) -> int | None:
    return int(value) if value else None


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    people = [{"name": r["name"], "rs": number(r["rajya_sabha_id"]), "ls": number(r["lok_sabha_list_id"]),
               "note": r["note"] or None, "f": PEOPLE} for r in read(PEOPLE)]
    links = [{"rs": int(r["rajya_sabha_id"]), "pid": int(r["person_id"]), "note": r["note"] or None, "f": LINKS}
             for r in read(LINKS)]
    seats = [{**r, "term": int(r["term"]), "f": SEATS} for r in read(SEATS)]
    print(f"{len(people)} people, {len(links)} links, {len(seats)} seats in the files.", flush=True)
    if args.dry_run:
        return
    with get_engine().begin() as conn:
        added = [0, 0, 0]
        for p in people:
            added[0] += conn.execute(text("""
                INSERT INTO pipeline.added_people (name, rajya_sabha_id, lok_sabha_list_id, note, imported_from)
                VALUES (:name, :rs, :ls, :note, :f) ON CONFLICT DO NOTHING"""), p).rowcount
        for link in links:
            added[1] += conn.execute(text("""
                INSERT INTO pipeline.rajya_sabha_links (rajya_sabha_id, person_id, note, imported_from)
                VALUES (:rs, :pid, :note, :f) ON CONFLICT DO NOTHING"""), link).rowcount
        for s in seats:
            added[2] += conn.execute(text("""
                INSERT INTO pipeline.added_people_seats (name, term, seat, state, party, source_url, imported_from)
                VALUES (:name, :term, :seat, :state, :party, :source_url, :f) ON CONFLICT DO NOTHING"""), s).rowcount
    print(f"Added {added[0]} people, {added[1]} links, {added[2]} seats.", flush=True)


if __name__ == "__main__":
    main()

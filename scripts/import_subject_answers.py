"""Copy the join and chain answers from the four files of the earlier flow into the table subject_pair_answers. One time.

The files are in tags/subject_groups/data/:
  joins_v1.tsv            the join step said `same`
  join_differents_v1.tsv  the join step said `different`
  cannot_links_v1.tsv     a `different` answer of the join step or the chain step (column source)
  chain_sames_v1.tsv      the chain step said `same`

An earlier run wrote the mark `reused` over the confidence of some rows. The original value is in the git history of
the files. This script takes it from there: first the row of the same pair, question, and decision. When no such row
exists, the row is a copy of the carry step under new keys. Then the script takes the one older row of the same question
and decision whose two groups are parts of the two groups of the copy, and records that pair in carried_from. A row
with no original value, or with two or more possible originals, gets no confidence.

A second run adds nothing. Each row goes in one transaction with the others: all of them, or none.

    source .venv/bin/activate && set -a && source .env && set +a
    python3 scripts/import_subject_answers.py --dry-run     # the counts, no write
    python3 scripts/import_subject_answers.py               # write, then check each file row against the table
"""
from __future__ import annotations

import argparse
import csv
import io
import subprocess
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from scripts.subject_answers import add_rows, check_row, ordered, read_rows

DATA = REPO / "tags" / "subject_groups" / "data"
FILES = ("joins_v1.tsv", "join_differents_v1.tsv", "cannot_links_v1.tsv", "chain_sames_v1.tsv")
REUSED = "reused"


def file_rows(name: str, rows: list[dict]) -> list[dict]:
    """The rows of one file in the form of the table. The question and the decision come from the file name, and
    for the cannot-links from the column source."""
    out = []
    for r in rows:
        if name == "joins_v1.tsv":
            question, decision = "join", "same"
        elif name == "join_differents_v1.tsv":
            question, decision = "join", "different"
        elif name == "cannot_links_v1.tsv":
            question, decision = r["source"], "different"
        elif name == "chain_sames_v1.tsv":
            question, decision = "chain", "same"
        else:
            raise ValueError(f"unknown file {name}")
        a, b = ordered(r["name_ids_a"], r["name_ids_b"])
        dist = r.get("centre_distance")
        out.append({"name_ids_a": a, "name_ids_b": b, "question": question, "decision": decision,
                    "confidence": r["confidence"] or None, "centre_distance": float(dist) if dist else None,
                    "imported_from": name})
    return out


def carried_original(row: dict, history: list[dict]) -> dict | None:
    """The one older row of the same question and decision whose two groups are parts of the two groups of `row`.
    None when no such row exists, or when two or more exist with different values."""
    a, b = set(row["name_ids_a"].split()), set(row["name_ids_b"].split())
    found = {}
    for h in history:
        if h["question"] != row["question"] or h["decision"] != row["decision"]:
            continue
        ha, hb = set(h["name_ids_a"].split()), set(h["name_ids_b"].split())
        if (ha <= a and hb <= b) or (ha <= b and hb <= a):
            found[(h["name_ids_a"], h["name_ids_b"], h["confidence"])] = h
    return next(iter(found.values())) if len(found) == 1 else None


def restore(rows: list[dict], history: list[dict]) -> tuple[list[dict], int, int, int]:
    """Replace the confidence `reused` with the original value (see the module text). history: the rows of the older
    versions of the files with the confidence high or low, newest first.
    Returns (rows, restored from the same pair, restored from a carried pair, left with no confidence)."""
    exact = {}
    for h in history:
        exact.setdefault((h["name_ids_a"], h["name_ids_b"], h["question"], h["decision"]), h["confidence"])
    out, same_pair, carried, lost = [], 0, 0, 0
    for r in rows:
        if r["confidence"] == REUSED:
            value = exact.get((r["name_ids_a"], r["name_ids_b"], r["question"], r["decision"]))
            if value:
                same_pair += 1
                r = dict(r, confidence=value)
            else:
                old = carried_original(r, history)
                if old:
                    carried += 1
                    r = dict(r, confidence=old["confidence"], carried_from=f"{old['name_ids_a']}|{old['name_ids_b']}")
                else:
                    lost += 1
                    r = dict(r, confidence=None)
        out.append(r)
    return out, same_pair, carried, lost


def read_file(text: str) -> list[dict]:
    return list(csv.DictReader(io.StringIO(text), delimiter="\t"))


def git_history() -> tuple[list[str], list[dict]]:
    """The commits of the files, newest first, and each row of their versions with the confidence high or low."""
    commits = subprocess.run(["git", "log", "--format=%h", "--", "tags/subject_groups/data/"], cwd=REPO,
                             capture_output=True, text=True, check=True).stdout.split()
    rows = []
    for commit in commits:
        for name in FILES:
            shown = subprocess.run(["git", "show", f"{commit}:tags/subject_groups/data/{name}"], cwd=REPO,
                                   capture_output=True, text=True)
            if shown.returncode == 0:
                rows += [r for r in file_rows(name, read_file(shown.stdout)) if r["confidence"] in ("high", "low")]
    return commits, rows


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="print the counts, write nothing")
    args = ap.parse_args()
    commits, history = git_history()
    print(f"{len(commits)} commits of the files, {len(history):,} older rows with a confidence")
    rows = []
    for name in FILES:
        got, same_pair, carried, lost = restore(file_rows(name, read_file((DATA / name).read_text(encoding="utf-8"))),
                                                history)
        bad = [p for r in got for p in check_row(r)]
        if bad:
            raise SystemExit(f"{name}: {len(bad)} bad rows, for example: {bad[0]}")
        print(f"{name}: {len(got):,} rows. `reused` restored from the same pair {same_pair}, from a carried pair "
              f"{carried}, left with no confidence {lost}")
        rows += got
    if args.dry_run:
        print("dry run: nothing written")
        return

    from db import get_engine
    from sqlalchemy import text
    engine = get_engine()
    with engine.begin() as conn:
        exists = conn.execute(text("SELECT to_regclass('subject_pair_answers')")).scalar()
        if not exists:
            raise SystemExit("the table subject_pair_answers does not exist. Run db/init/12-subject-answers.sql first.")
        added = add_rows(conn, rows, "job_folder")
    print(f"added {added:,} rows. The other {len(rows) - added:,} rows repeat a pair, question, and decision "
          f"that the table holds already.")

    with engine.connect() as conn:
        stored = read_rows(conn)
        n_total = conn.execute(text("SELECT count(*) FROM subject_pair_answers")).scalar()
        reused_left = conn.execute(text("SELECT count(*) FROM subject_pair_answers WHERE confidence IS NULL "
                                        "AND prompt_version = 'job_folder'")).scalar()
    have = {(r["name_ids_a"], r["name_ids_b"], r["question"], r["decision"]) for r in stored}
    missing = [r for r in rows if (r["name_ids_a"], r["name_ids_b"], r["question"], r["decision"]) not in have]
    counts = Counter((r["question"], r["decision"]) for r in stored)
    print(f"table: {n_total:,} rows, " + ", ".join(f"{q} {d} {n:,}" for (q, d), n in sorted(counts.items())))
    print(f"imported rows with no confidence: {reused_left}")
    print(f"file rows with no row in the table: {len(missing)}")
    if missing:
        sys.exit(1)


if __name__ == "__main__":
    main()

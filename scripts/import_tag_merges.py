"""Copy the old marks and the old review decisions of the tag merges into the database, one time. No model call.

The marks of 15 reviewer agents on 4,321 tag pairs go to pipeline.tag_pair_answers, with prompt_version job_folder.
The decisions of the manual review go to pipeline.tag_merge_decisions:
  merges_v1.tsv          the 185 accepted merges (decision merge)
  group_targets_v1.tsv   the kept tag of 6 groups (decision target)
  merge_candidates_v1    the 27 rejected merges (decision no). This file is not in git.

A second run adds no row. The script stops when the groups from the table differ from the groups from the files.

    set -a && source .env && set +a
    python3 scripts/import_tag_merges.py --dry-run
    python3 scripts/import_tag_merges.py
"""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sqlalchemy import text

from db import get_engine
from tag_merges import add_decisions, check_decision, load_groups, resolve

MARKS = "tags/near_duplicates/results/split_pairs_v1_marked.tsv"
CANDIDATES = "tags/near_duplicates/results/merge_candidates_v1.tsv"
MERGES = "tags/near_duplicates/data/merges_v1.tsv"
TARGETS = "tags/near_duplicates/data/group_targets_v1.tsv"


def read(path: str) -> list[dict]:
    with (ROOT / path).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f, delimiter="\t"))


def answer_rows() -> list[dict]:
    out = []
    for r in read(MARKS):
        a, b = r["tag_a"], r["tag_b"]
        keep = {"a": a, "b": b}.get(r["keep"]) if r["mark"] == "merge" else None
        if a > b:
            a, b = b, a
        out.append({"tag_a": a, "tag_b": b, "mark": r["mark"], "keep": keep, "confidence": r["confidence"] or None,
                    "note": r["note"] or None})
    return out


def decision_rows() -> dict[str, list[dict]]:
    cands = read(CANDIDATES)
    notes = {frozenset((c["tag_a"], c["tag_b"])): c["review_note"] for c in cands}
    no = [{"decision": "no", "tag_from": c["tag_a"], "tag_into": c["tag_b"], "reason": c["review_note"] or None}
          for c in cands if c["review"] == "no"]
    merges = [{"decision": "merge", "tag_from": m["tag_from"], "tag_into": m["tag_into"],
               "new_name": m["new_name"] or None, "new_type": m["new_type"] or None,
               "reason": m["note"] or notes.get(frozenset((m["tag_from"], m["tag_into"]))) or None}
              for m in read(MERGES)]
    targets = [{"decision": "target", "tag_from": None, "tag_into": t["target"], "new_name": t["new_name"] or None,
                "reason": t["note"] or None} for t in read(TARGETS)]
    return {CANDIDATES: no, MERGES: merges, TARGETS: targets}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    answers, decisions = answer_rows(), decision_rows()
    problems = [p for rows in decisions.values() for r in rows for p in check_decision(r)]
    if problems:
        raise SystemExit(f"stopped: {problems[:5]}")
    with get_engine().begin() as conn:
        have = conn.execute(text("SELECT count(*) FROM pipeline.tag_pair_answers WHERE imported_from = :f"),
                            {"f": MARKS}).scalar()
        if not have:
            conn.execute(text("""
                INSERT INTO pipeline.tag_pair_answers (tag_a, tag_b, mark, keep, confidence, note, prompt_version,
                                                       imported_from)
                VALUES (:tag_a, :tag_b, :mark, :keep, :confidence, :note, 'job_folder', :f)"""),
                [dict(r, f=MARKS) for r in answers])
        added = {f: add_decisions(conn, rows, f) for f, rows in decisions.items()}
        old = resolve(read(MERGES), read(TARGETS))
        new = load_groups(conn)
        same = [(g.target, g.members, g.final_name, g.new_type) for g in old] == \
               [(g.target, g.members, g.final_name, g.new_type) for g in new]
        print(f"answers: {len(answers)} in the file, {0 if have else len(answers)} added, {have} there before")
        for f, n in added.items():
            print(f"decisions from {f}: {len(decisions[f])} in the file, {n} added")
        print(f"groups from the files {len(old)}, from the table {len(new)}, the same: {same}")
        if not same:
            raise SystemExit("stopped: the groups differ, nothing written")
        if args.dry_run:
            conn.rollback()
            print("dry run: nothing written")


if __name__ == "__main__":
    main()

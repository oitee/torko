"""Load the final subjects into the tables subjects and subject_names.

It reads tags/subject_groups/results/subjects_final_v1.tsv (written by src/torko/enrich/subjects/subject_join.py final)
and the name IDs of each subject from tags/subject_groups/results/subjects_v1.tsv.
It replaces every row of both tables in one transaction, so a run after a rebuild leaves no old subject.
The parent tag of each subject comes from the table subject_parents (src/torko/enrich/subjects/subject_parents.py), by subject key.
A subject that the decision model did not decide yet has no parent. It calls no model.
In the same transaction, it saves the units of each subject (the column unit_keys of subjects_v1.tsv) in the table
subject_units. The next monthly run reads them in src/torko/enrich/subjects/subject_carry.py sort, to keep the answers of a unit that
only gained close names.

    source .venv/bin/activate && set -a && source .env && set +a
    python -m torko.enrich.subjects.load_subjects --dry-run
    python -m torko.enrich.subjects.load_subjects
"""
from __future__ import annotations

from torko.paths import REPO
import argparse
import csv
from pathlib import Path


from sqlalchemy import text

from torko.enrich.subjects.subject_answers import add_units, check_unit_rows, unit_rows

RESULTS = REPO / "tags" / "subject_groups" / "results"


def subject_rows(final_rows: list, name_ids: dict) -> list:
    """final_rows: rows of subjects_final_v1.tsv. name_ids: subject_id -> list of entity name IDs."""
    out = []
    for r in final_rows:
        ids = sorted(int(m) for m in name_ids[r["subject_id"]])
        out.append({"key": " ".join(map(str, ids)), "label": r["label"], "source": r["label_source"],
                    "n_names": int(r["n_names"]), "n_speeches": int(r["n_speeches"]),
                    "n_debates": int(r["n_debates"]), "names": ids})
    return out


def subject_units(final_rows: list, unit_keys: dict) -> dict:
    """subject key -> the keys of its units. unit_keys: subject_id -> the unit_keys text of subjects_v1.tsv."""
    out = {}
    for r in final_rows:
        units = [u.strip() for u in unit_keys[r["subject_id"]].split("|")]
        key = " ".join(map(str, sorted(int(m) for u in units for m in u.split())))
        out[key] = units
    return out


SYNC_PARENTS = """UPDATE subjects s SET parent_tag_id = p.parent_tag_id
    FROM subject_parents p WHERE p.subject_key = s.subject_key AND s.parent_tag_id IS DISTINCT FROM p.parent_tag_id"""


def main() -> None:
    from torko.db.engine import get_engine
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    final_rows = list(csv.DictReader((RESULTS / "subjects_final_v1.tsv").open(), delimiter="\t"))
    sub_rows = list(csv.DictReader((RESULTS / "subjects_v1.tsv").open(), delimiter="\t"))
    if sub_rows and "unit_keys" not in sub_rows[0]:
        raise SystemExit("subjects_v1.tsv has no column unit_keys. Run src/torko/enrich/subjects/subject_join.py subjects again.")
    name_ids = {r["subject_id"]: r["name_ids"].split() for r in sub_rows}
    engine = get_engine()
    rows = subject_rows(final_rows, name_ids)
    units = unit_rows(subject_units(final_rows, {r["subject_id"]: r["unit_keys"] for r in sub_rows}))
    bad = check_unit_rows(units)
    if bad:
        raise SystemExit(f"{len(bad)} problems in the units, for example {bad[0]}")
    with engine.connect() as conn:
        decided = {k for (k,) in conn.execute(text("SELECT subject_key FROM subject_parents"))}
    print(f"subjects {len(rows)}, names {sum(len(r['names']) for r in rows)}, "
          f"with a parent decision {sum(r['key'] in decided for r in rows)}, units {len(units)}")
    if args.dry_run:
        return
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM subject_names"))
        conn.execute(text("DELETE FROM subjects"))
        for r in rows:
            sid = conn.execute(text("""INSERT INTO subjects (subject_key, label, label_source, parent_tag_id, n_names, n_speeches, n_debates)
                VALUES (:key, :label, :source, NULL, :n_names, :n_speeches, :n_debates) RETURNING id"""), r).scalar()
            conn.execute(text("INSERT INTO subject_names (entity_name_id, subject_id) VALUES (:n, :s)"),
                         [{"n": n, "s": sid} for n in r["names"]])
        conn.execute(text(SYNC_PARENTS))
        n_units = add_units(conn, units)
    print(f"loaded. units saved {n_units} (0 when the set equals the newest saved set)")


if __name__ == "__main__":
    main()

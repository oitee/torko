#!/usr/bin/env python3
"""Add rows to the table pipeline.label_aliases. The table is the only store of these rows.

Each row says that one speaker label, in one Lok Sabha term, names one person. Two ways add rows:

  answers   choose one answer for each label from pipeline.label_resolutions (the answers of the label steps),
            and add each named label that has no row yet.
  list      add the rows of an outside list, a TSV file with the columns of COLUMNS. The column source must say
            how the list was made and checked.

Both ways check every row and stop on the first bad row. A row never replaces a row of the table. A label that the
table already gives to another person stops the run. --dry-run checks the rows and writes nothing.

Run before src/torko/ingest/populate_turns.py:
    python -m torko.identity.label_aliases answers --fallback <decider> --dry-run
    python -m torko.identity.label_aliases list <file.tsv> --dry-run
"""
from __future__ import annotations

from torko.paths import REPO
import argparse
import csv
from collections import Counter, defaultdict
from pathlib import Path

ROOT = REPO

from sqlalchemy import text  # noqa: E402

from torko.db.engine import get_engine  # noqa: E402
from torko.ingest.debate_fetch import is_crowd_label, is_presiding_label  # noqa: E402
from torko.identity.label_attribution import normalize_label  # noqa: E402

COLUMNS = ["loksabha", "speaker_label", "person_id", "member_name", "basis", "source"]
BASES = {"name_and_constituency", "name", "constituency", "office"}
NAMES = """
    SELECT p.id, coalesce(s.name, p.name) AS name FROM persons p
    LEFT JOIN LATERAL (SELECT name FROM speakers WHERE person_id = p.id ORDER BY lok_sabha_term DESC LIMIT 1) s ON true
"""
DATE = "2026-11-05"


def read_rows(path: Path) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE)
        if reader.fieldnames != COLUMNS:
            raise SystemExit(f"{path}: the header must be {COLUMNS}, not {reader.fieldnames}")
        return [dict(r, loksabha=int(r["loksabha"]), person_id=int(r["person_id"])) for r in reader]


def check_rows(rows: list[dict], terms: set[int], names: dict[int, str]) -> None:
    for n, r in enumerate(rows, 2):
        label = r["speaker_label"]
        if label != normalize_label(label) or not label:
            raise SystemExit(f"line {n}: the label is empty or not normalised: {label!r}")
        if is_presiding_label(label) or is_crowd_label(label):
            raise SystemExit(f"line {n}: a chair or crowd label never names a member: {label!r}")
        if r["loksabha"] not in terms:
            raise SystemExit(f"line {n}: unknown term {r['loksabha']}")
        if r["person_id"] not in names:
            raise SystemExit(f"line {n}: unknown person {r['person_id']}")
        if normalize_label(names[r["person_id"]]) != normalize_label(r["member_name"]):
            raise SystemExit(f"line {n}: member_name {r['member_name']!r} is not the roster name "
                             f"{names[r['person_id']]!r} of person {r['person_id']}")
        if r["basis"] not in BASES:
            raise SystemExit(f"line {n}: unknown basis {r['basis']!r}")
        if not r["source"]:
            raise SystemExit(f"line {n}: empty source")
    doubles = [k for k, c in Counter((r["loksabha"], r["speaker_label"]) for r in rows).items() if c > 1]
    if doubles:
        raise SystemExit(f"{len(doubles)} (term, label) pairs occur twice, for example {doubles[0]}")


def new_rows(rows: list[dict], have: dict[tuple[int, str], int]) -> list[dict]:
    """The rows that the table does not hold yet. A label that the table gives to another person stops the run."""
    clash = [r for r in rows if have.get((r["loksabha"], r["speaker_label"]), r["person_id"]) != r["person_id"]]
    if clash:
        r = clash[0]
        raise SystemExit(f"{len(clash)} labels already name another person, for example LS {r['loksabha']} "
                         f"{r['speaker_label']!r}: person {have[(r['loksabha'], r['speaker_label'])]}, "
                         f"not {r['person_id']}")
    return [r for r in rows if (r["loksabha"], r["speaker_label"]) not in have]


def source_text(decider: str) -> str:
    from torko.llm.decision_model import MODEL
    from torko.identity.resolver import PROMPT_VERSION
    if decider == "person":
        return f"manual review; {DATE}"
    if decider == "rule":
        return f"one member of the seat, and the name fits; {DATE}"
    if decider == "decision-model":
        return f"decision model {MODEL}, prompt {PROMPT_VERSION}, closed list, limit 0.8; {DATE}"
    return f"review against the member lists, with name and seat checks; {DATE}"


def answer_rows(conn, have: dict, names: dict[int, str], fallback: str | None) -> list[dict]:
    """One row for each label of pipeline.label_resolutions that names a person and has no row in the table."""
    from torko.identity.final import choose, person_key
    from torko.identity.labels import read_label
    rows = conn.execute(text("SELECT loksabha, speaker_label, decided_by, answer, probability FROM label_resolutions")).all()
    people = conn.execute(text("SELECT id, name, rajya_sabha_id, sansad_id FROM persons")).all()
    links = {f"RS{p.rajya_sabha_id}": p.id for p in people if p.rajya_sabha_id}
    added = {f"NEW:{p.name.lower().replace(' ', '-')}": p.id for p in people if not p.sansad_id and not p.rajya_sabha_id}
    answers: dict[tuple[int, str], dict] = defaultdict(dict)
    for r in rows:
        answers[(r.loksabha, r.speaker_label)][r.decided_by] = (r.answer, r.probability)
    out, unknown = [], set()
    for (term, label), by in sorted(answers.items()):
        picked = choose(by, fallback)
        clean = normalize_label(label)
        if not picked or (term, clean) in have or is_presiding_label(clean) or is_crowd_label(clean):
            continue
        answer, decider = picked
        pid = person_key(answer, links, added)
        if pid is None:
            if answer[:2] in ("RS", "LS") or answer.startswith("NEW:"):
                unknown.add(answer)
            continue
        basis = "name_and_constituency" if read_label(clean).seat else "name"
        out.append({"loksabha": term, "speaker_label": clean, "person_id": pid, "member_name": names[pid],
                    "basis": basis, "source": source_text(decider)})
    if unknown:
        raise SystemExit(f"answers with no person: {sorted(unknown)}")
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="step", required=True)
    a = sub.add_parser("answers", help="add the named labels of pipeline.label_resolutions")
    a.add_argument("--fallback", help="the decider to use when no other answer stands")
    a.add_argument("--dry-run", action="store_true")
    lst = sub.add_parser("list", help="add the rows of an outside list")
    lst.add_argument("file", type=Path)
    lst.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    with get_engine().begin() as conn:
        terms = {r[0] for r in conn.execute(text("SELECT number FROM lok_sabhas"))}
        names = dict(conn.execute(text(NAMES)).all())
        have = {(r.loksabha, r.speaker_label): r.person_id for r in
                conn.execute(text("SELECT loksabha, speaker_label, person_id FROM label_aliases"))}
        rows = answer_rows(conn, have, names, args.fallback) if args.step == "answers" else read_rows(args.file)
        check_rows(rows, terms, names)
        add = new_rows(rows, have)
        if add and not args.dry_run:
            conn.execute(text("""
                INSERT INTO label_aliases (loksabha, speaker_label, person_id, basis, source)
                VALUES (:loksabha, :speaker_label, :person_id, :basis, :source)"""), add)
    by_term = Counter(r["loksabha"] for r in add)
    print(f"{len(rows)} rows checked. {len(add)} new rows "
          f"({', '.join(f'LS {t}: {c}' for t, c in sorted(by_term.items())) or 'none'}). Table: {len(have)} rows before.")
    print("DRY RUN: nothing written." if args.dry_run else "Stored.")


if __name__ == "__main__":
    main()

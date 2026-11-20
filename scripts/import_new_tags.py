"""Copy the old new-tag reviews, fills, and descriptions into the database, one time. No model call.

  tags/subject_groups/data/new_tag_reviews_v1.tsv   2,759 subjects: the agent answer goes to pipeline.new_tag_answers,
                                                    and the answer after the manual review goes to new_tag_decisions.
  tags/new_tags/data/fills_v1.tsv                   a type or domain for a tag with none: folded into the decisions.
  tags/new_tags/data/descriptions_v1.tsv            the LLM description of each new tag: new_tag_descriptions.

A second run adds no row. The script stops, and writes nothing, when the tag list from the tables differs from
tags/new_tags/results/new_tags_v1.tsv, the list in use.

    set -a && source .env && set +a
    python3 scripts/import_new_tags.py --dry-run
    python3 scripts/import_new_tags.py
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sqlalchemy import text

from db import get_engine
from scripts.build_new_tags import read_tsv, tag_list
from scripts.load_tags import parse_rows

REVIEWS = "tags/subject_groups/data/new_tag_reviews_v1.tsv"
FILLS = "tags/new_tags/data/fills_v1.tsv"
DESCRIPTIONS = "tags/new_tags/data/descriptions_v1.tsv"
LIST = "tags/new_tags/results/new_tags_v1.tsv"
EDIT_FIELDS = ("decision", "tag", "name", "type", "domain", "aliases", "rename_tag")


def parse_edit(note: str) -> dict[str, str]:
    """The `field=value` pairs of a review note. The text after `reason:` and any other part are ignored."""
    out = {}
    for part in note.split(" | "):
        m = re.match(r"^(?:keep )?(" + "|".join(EDIT_FIELDS) + r")=(.*)$", part.strip())
        if m:
            out[m.group(1)] = m.group(2).strip()
    return out


def none(v):
    return (v or "").strip() or None


def rows_of(reviews: list[dict], fills: list[dict]) -> tuple[list[dict], list[dict]]:
    """(answer rows, decision rows). A fill sets its field on each decision `new` of its tag name."""
    fill = {(f["tag"].casefold(), f["field"]): f["value"] for f in fills}
    answers, decisions = [], []
    for r in reviews:
        base = {"subject_key": r["name_ids"], "asked": r["round"]}
        answers.append({**base, **{f: none(r[f]) for f in ("decision", "tag", "name", "type", "domain", "note")}})
        f = {k: none(r[k]) for k in ("decision", "tag", "name", "type", "domain")}
        f["aliases"] = None
        edited = r["review"] == "edit"
        if edited:
            f.update({k: none(v) for k, v in parse_edit(r["review_note"]).items() if k != "rename_tag"})
        if f["decision"] == "disputed":
            continue
        if f["decision"] == "new":
            for field in ("type", "domain"):
                f[field] = fill.get((f["name"].strip().casefold(), field), f[field])
        decisions.append({**base, **f, "edited": edited, "reason": none(r["review_note"])})
    return answers, decisions


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    answers, decisions = rows_of(read_tsv(ROOT / REVIEWS), read_tsv(ROOT / FILLS))
    desc = read_tsv(ROOT / DESCRIPTIONS)
    with get_engine().begin() as conn:
        have = conn.execute(text("SELECT count(*) FROM pipeline.new_tag_answers WHERE imported_from = :f"),
                            {"f": REVIEWS}).scalar()
        if not have:
            conn.execute(text("""
                INSERT INTO pipeline.new_tag_answers (subject_key, decision, tag, name, type, domain, note,
                                                      prompt_version, imported_from, created_at)
                VALUES (:subject_key, :decision, :tag, :name, :type, :domain, :note, 'job_folder', :f, :asked)"""),
                [dict(r, f=REVIEWS) for r in answers])
            conn.execute(text("""
                INSERT INTO pipeline.new_tag_decisions (subject_key, decision, tag, name, type, domain, aliases,
                                                        edited, reason, imported_from, created_at)
                VALUES (:subject_key, :decision, :tag, :name, :type, :domain, :aliases, :edited, :reason, :f,
                        :asked)"""), [dict(r, f=REVIEWS) for r in decisions])
            models = {}
            for m in {r["model"] for r in desc}:
                from llm import model_id
                models[m] = model_id(conn, m)
            conn.execute(text("""
                INSERT INTO pipeline.new_tag_descriptions (tag, description, model_id, prompt_version, imported_from)
                VALUES (:tag, :description, :m, 'describe_v1', :f)"""),
                [{"tag": r["tag"], "description": r["description"], "m": models[r["model"]], "f": DESCRIPTIONS}
                 for r in desc])
        rows, problems = tag_list(conn)
        old = parse_rows(ROOT / LIST)
        key = lambda r: (r["tag"], r["type"], r["subtype"], r["domain"], r["description"], r["aliases"],
                         r["debate_count"])
        same = sorted(map(key, rows)) == sorted(map(key, old))
        print(f"answers {len(answers)}, decisions {len(decisions)}, descriptions {len(desc)}; "
              f"{'added' if not have else 'there before, nothing added'}")
        print(f"tag list from the tables {len(rows)}, problems {len(problems)}, in use {len(old)}, the same: {same}")
        for p in problems[:5]:
            print("  problem:", p)
        if not same or problems:
            diff = sorted(set(map(key, rows)) ^ set(map(key, old)))[:6]
            for d in diff:
                print("  differs:", d[:4])
            raise SystemExit("stopped: nothing written")
        if args.dry_run:
            conn.rollback()
            print("dry run: nothing written")


if __name__ == "__main__":
    main()

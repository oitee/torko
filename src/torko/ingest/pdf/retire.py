"""Delete the provisional debates of sittings, with every row that depends on them, in one transaction.

    python -m torko.ingest.pdf.retire --all --dry-run        # the counts that a retire of all sittings deletes
    python -m torko.ingest.pdf.retire --all                  # go back to the HTML only
    python -m torko.ingest.pdf.retire --sitting 30/11/2026   # every version of one day

Five links stop a delete on purpose: speeches and turns to debates, and turns, speech_extractions, speech_items and
speech_summary_embeddings to speeches (db/init/23-debate-id.sql). They stop a new parse from deleting paid answers.
So this module deletes those rows itself, in this order: the answers of the speeches, the turns, the speeches, the
debates. The other rows go by ON DELETE CASCADE: the word search, the stances, the points, the bill links, the bill
extractions, and the stage rows of the daily job. Run the stage `published` after a retire, so that the built views
and the cache lose the old rows.

The bills of the deleted debates: a bills row that no debate uses any more is deleted. Each other bill is marked
(bills.summary_input_sha256 is NULL), so that merge_bills writes its joined summary again on the next run.

Before the delete, the token counts of the deleted answers go into app.sittings.tokens, so the cost of a version stays
known after the version is gone. The sitting rows stay, with a new state.
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime

from sqlalchemy import text

from torko.db.engine import get_engine

COUNT_SQL = {
    "debates": "SELECT count(*) FROM debates WHERE id = ANY(:d)",
    "speeches": "SELECT count(*) FROM speeches WHERE debate_id = ANY(:d)",
    "turns": "SELECT count(*) FROM turns WHERE debate_id = ANY(:d)",
    "summaries": "SELECT count(*) FROM speech_extractions WHERE speech_id = ANY(:s)",
    "tag_candidates": "SELECT count(*) FROM speech_items WHERE speech_id = ANY(:s)",
    "stances": "SELECT count(*) FROM speech_stances WHERE speech_id = ANY(:s)",
    "points": "SELECT count(*) FROM speech_arguments WHERE speech_id = ANY(:s)",
    "bill_links": "SELECT count(*) FROM debate_bills WHERE debate_id = ANY(:d)",
}

# The token counts of the answers that the paid steps store. The tag check and the points store none.
TOKENS_SQL = """
    SELECT
      coalesce(sum((x.tokens->>'input')::bigint), 0) AS summary_input,
      coalesce(sum((x.tokens->>'output')::bigint), 0) + coalesce(sum((x.tokens->>'thinking')::bigint), 0) AS summary_output,
      (SELECT coalesce(sum((b.tokens->>'input')::bigint), 0) FROM bill_extractions b WHERE b.debate_id = ANY(:d))
          AS bills_input,
      (SELECT coalesce(sum((b.tokens->>'output')::bigint), 0) + coalesce(sum((b.tokens->>'thinking')::bigint), 0)
       FROM bill_extractions b WHERE b.debate_id = ANY(:d)) AS bills_output,
      (SELECT coalesce(sum(st.tokens), 0) FROM speech_stances st WHERE st.speech_id = ANY(:s)) AS stances_input
    FROM speech_extractions x WHERE x.speech_id = ANY(:s)"""


def debates_of(conn, sitting_ids: list[int]) -> list[int]:
    return list(conn.execute(text("SELECT id FROM debates WHERE sitting_id = ANY(:s) ORDER BY id"),
                             {"s": sitting_ids}).scalars())


def speeches_of(conn, debate_ids: list[int]) -> list[int]:
    return list(conn.execute(text("SELECT id FROM speeches WHERE debate_id = ANY(:d)"), {"d": debate_ids}).scalars())


def counts(conn, sitting_ids: list[int]) -> dict[str, int]:
    """The rows that a retire of these sittings deletes."""
    d = debates_of(conn, sitting_ids)
    s = speeches_of(conn, d)
    return {name: conn.execute(text(sql), {"d": d, "s": s}).scalar() for name, sql in COUNT_SQL.items()}


def tokens(conn, debate_ids: list[int], speech_ids: list[int]) -> dict[str, int]:
    row = conn.execute(text(TOKENS_SQL), {"d": debate_ids, "s": speech_ids}).mappings().one()
    return {k: int(v) for k, v in row.items()}


def add_tokens(old: dict, new: dict) -> dict:
    return {k: int(old.get(k, 0)) + int(new.get(k, 0)) for k in set(old) | set(new)}


def bills_of(conn, debate_ids: list[int]) -> list[int]:
    """The bills rows that these debates use, with the rows that they are merged into."""
    return list(conn.execute(text("""
        SELECT DISTINCT x.id FROM debate_bills d JOIN bills b ON b.id = d.bill_id JOIN bills x ON x.id IN (b.id, b.merged_into)
        WHERE d.debate_id = ANY(:d) ORDER BY x.id"""), {"d": debate_ids}).scalars())


# A row of these bills that nothing uses any more: no debate, no row merged into it, and no stance or point of a speech.
UNUSED_BILLS = """
    SELECT b.id FROM bills b
    WHERE b.id = ANY(:b)
      AND NOT EXISTS (SELECT 1 FROM debate_bills d WHERE d.bill_id = b.id)
      AND NOT EXISTS (SELECT 1 FROM bills m WHERE m.merged_into = b.id)
      AND NOT EXISTS (SELECT 1 FROM speech_stances s WHERE s.bill_id = b.id)
      AND NOT EXISTS (SELECT 1 FROM speech_arguments a WHERE a.bill_id = b.id)
      AND NOT EXISTS (SELECT 1 FROM argument_extractions e WHERE e.bill_id = b.id)"""


def clean_bills(conn, bill_ids: list[int]) -> int:
    """Delete the bills rows that lost their last debate, and mark the others for a new joined summary. Returns the count
    of the deleted rows."""
    deleted = 0
    while True:   # a deleted row can free the row that it was merged into
        unused = list(conn.execute(text(UNUSED_BILLS), {"b": bill_ids}).scalars())
        if not unused:
            break
        conn.execute(text("UPDATE bills SET next_id = NULL WHERE next_id = ANY(:b)"), {"b": unused})
        conn.execute(text("DELETE FROM bill_arguments WHERE bill_id = ANY(:b)"), {"b": unused})
        conn.execute(text("DELETE FROM bills WHERE id = ANY(:b)"), {"b": unused})
        deleted += len(unused)
    conn.execute(text("UPDATE bills SET summary_input_sha256 = NULL WHERE id = ANY(:b)"), {"b": bill_ids})
    return deleted


def retire(conn, sitting_ids: list[int], state: str, note: str | None = None) -> dict[str, int]:
    """Delete the debates of the sittings and every row that depends on them. Set each sitting to `state`.

    The caller owns the transaction: a failure leaves no half-deleted day. Returns the counts of the deleted rows.
    """
    if not sitting_ids:
        return {}
    deleted = counts(conn, sitting_ids)
    for sitting in sitting_ids:
        d = debates_of(conn, [sitting])
        s = speeches_of(conn, d)
        used = tokens(conn, d, s)
        old = conn.execute(text("SELECT tokens FROM sittings WHERE id = :i"), {"i": sitting}).scalar() or {}
        conn.execute(text("UPDATE sittings SET tokens = CAST(:t AS jsonb) WHERE id = :i"),
                     {"t": json.dumps(add_tokens(old, used)), "i": sitting})
    d = debates_of(conn, sitting_ids)
    s = speeches_of(conn, d)
    bills = bills_of(conn, d)
    conn.execute(text("DELETE FROM speech_items WHERE speech_id = ANY(:s)"), {"s": s})
    conn.execute(text("DELETE FROM speech_summary_embeddings WHERE speech_id = ANY(:s)"), {"s": s})
    conn.execute(text("DELETE FROM speech_extractions WHERE speech_id = ANY(:s)"), {"s": s})
    conn.execute(text("DELETE FROM turns WHERE debate_id = ANY(:d)"), {"d": d})
    conn.execute(text("DELETE FROM speeches WHERE debate_id = ANY(:d)"), {"d": d})
    conn.execute(text("DELETE FROM debates WHERE id = ANY(:d)"), {"d": d})
    deleted["bills"] = clean_bills(conn, bills)
    conn.execute(text("UPDATE sittings SET state = :st, note = coalesce(:n, note), state_at = now() WHERE id = ANY(:s)"),
                 {"st": state, "n": note, "s": sitting_ids})
    return deleted


def sittings_of_day(conn, day: str) -> list[int]:
    """Every version of a day that still has debates or waits: dd/mm/yyyy."""
    iso = datetime.strptime(day, "%d/%m/%Y").date()
    return list(conn.execute(text("""
        SELECT id FROM sittings WHERE sitting_date = :d AND state IN ('processing', 'awaiting_review', 'published')
        ORDER BY id"""), {"d": iso}).scalars())


def live_sittings(conn) -> list[int]:
    return list(conn.execute(text(
        "SELECT id FROM sittings WHERE state IN ('processing', 'awaiting_review', 'published') ORDER BY id")).scalars())


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    scope = ap.add_mutually_exclusive_group(required=True)
    scope.add_argument("--all", action="store_true", help="every provisional sitting")
    scope.add_argument("--sitting", help="every version of one day, as dd/mm/yyyy")
    ap.add_argument("--dry-run", action="store_true", help="print the counts and delete nothing")
    args = ap.parse_args()
    with get_engine().begin() as conn:
        ids = live_sittings(conn) if args.all else sittings_of_day(conn, args.sitting)
        found = counts(conn, ids)
        print(f"{len(ids)} sittings. Rows to delete: " + ", ".join(f"{k} {v}" for k, v in found.items()), flush=True)
        if args.dry_run or not ids:
            return
        retire(conn, ids, "rejected" if args.sitting else "replaced",
               note="retired by hand" if args.all else None)
    print("Done. Run the stage `published` (make published) to rebuild the built views and the cache.", flush=True)


if __name__ == "__main__":
    main()

"""Replace the provisional debates of a day with the corrected HTML debates of sansad.in (the swap).

    python -m torko.ingest.pdf.corrected --ready                    # the days that wait, and the days that are ready
    python -m torko.ingest.pdf.corrected --date 30/11/2026 --dry-run
    python -m torko.ingest.pdf.corrected --date 30/11/2026          # the swap of one day, by hand
    python -m torko.ingest.pdf.corrected --auto                     # the daily job: a swap of each ready day, or only
                                                                    # a report when TORKO_CORRECTED_SWAP is off

sansad.in publishes the corrected HTML debates of a sitting one to three months after the uncorrected PDF. The HTML
import never takes a debate of a day that has provisional debates (import_debates.provisional_dates), so two versions
of one day are never on the site. The import writes the search records that it holds back into HELD_FILE, by day.

A day is ready when its list of held debates did not change for TORKO_CORRECTED_WAIT_DAYS days. sansad.in can publish
the debates of one day over several days, and a swap of a part of a day would take debates off the site.

The swap of a day:
    1. Download every held HTML debate of the day. One failed download changes nothing.
    2. In one transaction: write the HTML debates, and retire every provisional sitting of the day with the state
       `replaced` (retire.py deletes their debates, speeches, turns and paid answers). The site never shows the day two
       times, and never shows the day with no debate.
    3. The same night, `torko.jobs.status register` gives the new debates the stage `fetched`, and the paid stages work
       on them like on any new debate. The parse uses the name decisions of the review of the day for a label that it
       cannot link (populate_turns).

A link to a speech of the provisional text stops working after the swap: the speech is deleted. The provisional pages
carry noindex and are not in the sitemap, so search engines do not hold them.
"""
from __future__ import annotations

import argparse
import json
from datetime import date, datetime
from pathlib import Path

from sqlalchemy import text

from torko.db.engine import get_engine
from torko.ingest import import_debates
from torko.ingest.pdf import config, retire
from torko.paths import VAR

HELD_FILE = VAR / "pdf" / "held_html.json"


# --- the file of held debates --------------------------------------------------------------------------------------

def key_of(rec: dict) -> list[int]:
    return [int(rec["session"]), int(rec["dbSlno"])]


def read_held(path: Path | None = None) -> dict:
    """{iso day: {"term", "records", "first_seen", "changed"}}. Empty when the file does not exist."""
    path = path or HELD_FILE
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def write_held(state: dict, path: Path | None = None) -> None:
    path = path or HELD_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def update_held(state: dict, term: int, held: list[dict], today: date) -> dict:
    """The new state after one walk of the search of a term. `held` is the list of the search records that the import
    held back. A day keeps its date `changed` while its set of debates stays the same. A day of this term with no held
    record leaves the file: its provisional debates are gone, or sansad.in removed the records."""
    by_day: dict[str, list[dict]] = {}
    for rec in held:
        day = import_debates.parse_sansad_date(rec.get("debateDate"))
        by_day.setdefault(day.isoformat(), []).append(rec)
    out = {iso: entry for iso, entry in state.items() if entry["term"] != term}
    for iso, recs in by_day.items():
        recs = sorted(recs, key=key_of)
        old = state.get(iso)
        same = old is not None and sorted(key_of(r) for r in old["records"]) == [key_of(r) for r in recs]
        out[iso] = {
            "term": term,
            "records": recs,
            "first_seen": old["first_seen"] if old else today.isoformat(),
            "changed": old["changed"] if same else today.isoformat(),
        }
    return out


def days_unchanged(entry: dict, today: date) -> int:
    return (today - date.fromisoformat(entry["changed"])).days


def ready_days(state: dict, today: date, wait_days: int) -> list[str]:
    return sorted(iso for iso, entry in state.items() if days_unchanged(entry, today) >= wait_days)


def status_lines(state: dict, today: date, wait_days: int) -> list[str]:
    """One line for each day of corrected text that waits, for the run report."""
    lines = []
    for iso in sorted(state):
        entry = state[iso]
        n, waited = len(entry["records"]), days_unchanged(entry, today)
        mark = "READY for the swap" if waited >= wait_days else f"unchanged for {waited} of {wait_days} days"
        lines.append(f"{iso}: {n} corrected debates on sansad.in, {mark}")
    return lines


# --- the swap -------------------------------------------------------------------------------------------------------

def live_sittings_of(conn, day: date) -> list[int]:
    return list(conn.execute(text("""
        SELECT id FROM sittings WHERE sitting_date = :d AND state IN ('processing', 'awaiting_review', 'published')
        ORDER BY id"""), {"d": day}).scalars())


def download(term: int, records: list[dict], fetch=None) -> tuple[list[dict], list[str]]:
    """The rows of the HTML debates, and the errors. The caller writes nothing when there is an error."""
    fetch = fetch or import_debates.fetch_one
    rows, errors = [], []
    for rec in records:
        row, err = fetch(term, rec)
        if err:
            errors.append(err)
        elif row is not None:
            rows.append(row)
    return rows, errors


def swap(engine, term: int, day: date, records: list[dict], dry_run: bool = False, fetch=None) -> str:
    """The swap of one day. Returns a line for the log."""
    iso = day.isoformat()
    if not records:
        return f"{iso}: no corrected debate held for this day, nothing to swap"
    with engine.connect() as conn:
        sittings = live_sittings_of(conn, day)
        found = retire.counts(conn, sittings) if sittings else {}
    if dry_run:
        return (f"{iso}: would write {len(records)} corrected debates and retire sittings {sittings} "
                f"({found.get('debates', 0)} provisional debates, {found.get('speeches', 0)} speeches)")
    rows, errors = download(term, records, fetch)
    if errors:
        return f"{iso}: ERROR, {len(errors)} of {len(records)} downloads failed, nothing changed: {errors[0]}"
    wrong_day = [r for r in rows if r.get("debate_date") != day]
    if wrong_day:
        return f"{iso}: ERROR, {len(wrong_day)} downloaded debates have another date, nothing changed"
    with engine.begin() as conn:
        conn.execute(import_debates.UPSERT, rows)
        deleted = retire.retire(conn, sittings, "replaced", note="replaced by the corrected text")
    return (f"{iso}: swap done: {len(rows)} corrected debates written, sittings {sittings} replaced "
            f"({deleted.get('debates', 0)} provisional debates removed)")


# --- the command ----------------------------------------------------------------------------------------------------

def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    what = ap.add_mutually_exclusive_group(required=True)
    what.add_argument("--ready", action="store_true", help="print the days of corrected text that wait")
    what.add_argument("--date", help="the swap of one day, as dd/mm/yyyy")
    what.add_argument("--auto", action="store_true",
                      help="the daily job: a swap of each ready day when TORKO_CORRECTED_SWAP is auto, else a report")
    ap.add_argument("--dry-run", action="store_true", help="print what a swap would do, and change nothing")
    args = ap.parse_args()

    cfg = config.load()
    today = date.today()
    state = read_held()
    for line in status_lines(state, today, cfg.corrected_wait_days) or ["no corrected debate waits"]:
        print(f"corrected text: {line}", flush=True)
    if args.ready:
        return

    if args.date:
        days = [datetime.strptime(args.date, "%d/%m/%Y").date().isoformat()]
    else:
        days = ready_days(state, today, cfg.corrected_wait_days)
        if days and not cfg.corrected_swap:
            print(f"corrected text: {len(days)} days ready. TORKO_CORRECTED_SWAP is off, so no swap. "
                  f"Swap one day by hand: python -m torko.ingest.pdf.corrected --date DD/MM/YYYY", flush=True)
            return

    engine = get_engine()
    for iso in days:
        entry = state.get(iso)
        if entry is None:
            print(f"corrected text: {iso}: no corrected debate held for this day, nothing to swap", flush=True)
            continue
        line = swap(engine, entry["term"], date.fromisoformat(iso), entry["records"], args.dry_run)
        print(f"corrected text: {line}", flush=True)
        if "swap done" in line:
            state.pop(iso)
            write_held(state)
    if any(iso in state for iso in days) and not args.dry_run:
        print("corrected text: a day stays in the list and is tried again on the next run", flush=True)


if __name__ == "__main__":
    main()

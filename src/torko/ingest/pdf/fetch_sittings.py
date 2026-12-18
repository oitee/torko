"""Read the uncorrected PDFs of the sitting days of the current session into provisional debates.

    python -m torko.ingest.pdf.fetch_sittings --term 18
    python -m torko.ingest.pdf.fetch_sittings --term 18 --date 30/11/2026      # one day only
    python -m torko.ingest.pdf.fetch_sittings --term 18 --dry-run              # print what a run would read

The step reads its mode from config.py. In the mode html it stops at once and reads nothing.

For each day of the current session on or after TORKO_PDF_FROM:
    1. Ask sansad.in for the file list of the day, and the size of each file. A day with no file waits.
    2. Compare the fingerprint of the list with the last version of the day in app.sittings. The same fingerprint
       means that nothing changed, and the day is not read again.
    3. A new or changed day is read from nothing: the Full Day PDF, or else the hourly PDFs in time order.
       When the text of the read is the same as the text of the last version (the same content hash: section
       numbers, titles, types and bodies, with no Question Hour and no file address), sansad.in changed only the
       files, not the text. The last version then keeps its state and its debates. It gets the new file list, the
       new fingerprint, and the new PDF addresses of its debates. No paid stage runs again.
    4. The quality gate reads the counts. A day that fails gets a sitting row with the state failed_gate and no debate.
    5. A day that passes gets a sitting row with the state processing, and one provisional debate for each section.
       Question Hour sections are not written. The command `python -m torko.jobs.status register` then gives the new
       debates the stage `fetched`, and the paid stages of the daily job work on them as on any new debate.
An older version that is still in processing is retired at once. An older version that is published stays on the
site until the new version is published (promote.py).

A day that has HTML debates is never read: two versions of one day must not be on the site.

An error of one day (for example a sansad.in request that fails) goes to the log as "<date>: ERROR ...", and the step
ends with success, so the rest of the nightly job runs. The day is read again on the next night. The errors of the
last run are in var/pdf/fetch_errors.txt, and report.py prints them at the end of the run log.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
from datetime import date, datetime
from pathlib import Path

from sqlalchemy import text

from torko.db.engine import get_engine
from torko.ingest.pdf import config, files, gate, kinds, layout, retire
from torko.paths import VAR

ERRORS_FILE = VAR / "pdf" / "fetch_errors.txt"   # the errors of the last run, for report.py


def log(msg: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


# --- the current session -------------------------------------------------------------------------------------------

def current_session(term: int) -> tuple[int, list[str]] | None:
    """The newest session of the term that has sitting dates, and its dates (yyyy-mm-dd)."""
    last = None
    for session in range(1, files.MAX_SESSIONS + 1):
        dates = files.session_dates(term, session)
        if not dates:
            break
        last = (session, dates)
    return last


# --- the debates of one read ---------------------------------------------------------------------------------------

def simple_html(section: dict, with_title: bool = True) -> str:
    """The body of a provisional debate in the form that the HTML parser reads: one <p> for each paragraph, and the
    label of a turn in bold before a colon. The title is the first paragraph, in bold with no colon.

    with_title=False leaves the title out. The title of a clause section in the body of its bill would become words of
    the speaker before it."""
    parts = [f"<p><b>{html.escape(section['title'])}</b></p>"] if with_title else []
    for turn in section["turns"]:
        paras = turn["text"].split("\n\n")
        first = f"<b>{html.escape(turn['label'])}:</b> " if turn["label"] else ""
        parts.append(f"<p>{first}{html.escape(paras[0])}</p>")
        parts += [f"<p>{html.escape(p)}</p>" for p in paras[1:]]
    return "\n".join(parts)


def debate_rows(sections: list[dict], used: list[dict], term: int, session: int, day: date, sitting_id: int) -> list[dict]:
    """One row of app.debates for each section that is written. Pure, so a test can read it.

    used: the files of the read, [{"name", "url", "size"}], in the order of the read. section_no is the place of the
    section in the read, from 1, so the numbers of one read never change. Question Hour sections are not written. A
    clause section of a bill is not a debate of its own: its text goes at the end of the debate of the bill.
    """
    rows = []
    parents = kinds.clause_parents([s["title"] for s in sections])
    for number, (section, (kind, type_string)) in enumerate(zip(sections, kinds.section_types(sections)), 1):
        if kind == kinds.QUESTION_HOUR or not section["turns"] or parents.get(number - 1) is not None:
            continue
        where = used[section.get("pdf_file") or 0]
        page = section.get("pdf_page") or 1
        clauses = [sections[i] for i, parent in parents.items() if parent == number - 1 and sections[i]["turns"]]
        body = "\n".join([simple_html(section), *(simple_html(s, with_title=False) for s in clauses)])
        rows.append({
            "loksabha": term, "session": session, "sitting_id": sitting_id, "section_no": number,
            "raw_html": body, "raw_html_sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
            "title": None if section["title"] == layout.START_TITLE else section["title"],
            "debate_type": type_string, "debate_date": day,
            "source_url": f"{where['url']}#page={page}",
            "extra": json.dumps({"pdf": {"file": where["name"], "page": page, "printed_page": section["start_page"],
                                         "kind": kind}}, ensure_ascii=False),
        })
    return rows


def content_hash(rows: list[dict]) -> str:
    """The sha256 of the text of the debates of one read, with no file address and no sitting id."""
    content = [(r["section_no"], r["title"], r["debate_type"], r["raw_html"]) for r in rows]
    return hashlib.sha256(json.dumps(content, ensure_ascii=False).encode("utf-8")).hexdigest()


INSERT_DEBATE = text("""
    INSERT INTO debates (loksabha, session, dbslno, sitting_id, section_no, source, type_source, raw_html, mp_list_raw,
                         title, debate_type, debate_date, source_url, raw_html_sha256, extra)
    VALUES (:loksabha, :session, NULL, :sitting_id, :section_no, 'uncorrected', 'heading', :raw_html, '[]',
            :title, :debate_type, :debate_date, :source_url, :raw_html_sha256, CAST(:extra AS jsonb))""")


# --- one day -------------------------------------------------------------------------------------------------------

def last_version(conn, term: int, day: date):
    """The newest version of the day. The key is the term and the date, not the session: sansad.in can list one day
    under two session numbers. Example: on 10 December 2026 it listed 3 December under session 9, and on the next
    night under session 8 again. A key with the session made a second paid read of the same text."""
    return conn.execute(text("""
        SELECT id, version, fingerprint, state, content_sha256 FROM sittings
        WHERE term = :t AND sitting_date = :d ORDER BY version DESC LIMIT 1"""),
        {"t": term, "d": day}).mappings().first()


def has_html(conn, day: date) -> bool:
    return bool(conn.execute(text("SELECT 1 FROM debates WHERE debate_date = :d AND source = 'html' LIMIT 1"),
                             {"d": day}).scalar())


def read_day(listed: list[dict], folder: Path) -> tuple[list[dict], list[dict], dict]:
    """Download the files that the read uses and read them. Returns (the files used, the sections, the counts)."""
    by_name = {f["name"]: f for f in listed}
    use = files.day_files([{"fileName": f["name"], "fileUrl": f["url"]} for f in listed])
    paths = [files.download(item, folder) for item in use]
    sections, stats = layout.build_sections(layout.read_files(paths))
    return [by_name[item["fileName"].strip()] for item in use], sections, gate.day_counts(sections, stats)


def fetch_day(engine, term: int, session: int, iso: str, dry_run: bool = False) -> str:
    """Read one day when it is new or changed. Returns a line for the log."""
    day = date.fromisoformat(iso)
    with engine.connect() as conn:
        if has_html(conn, day):
            return f"{iso}: has HTML debates, not read"
        prev = last_version(conn, term, day)
    listed = files.with_sizes(files.file_list(term, session, day.strftime("%d/%m/%Y")))
    if not listed:
        return f"{iso}: no PDF file yet"
    fp = files.fingerprint(listed)
    full = files.is_complete([{"fileName": f["name"]} for f in listed])
    if prev is not None and prev["fingerprint"] == fp:
        return f"{iso}: no change since version {prev['version']} ({prev['state']})"
    version = (prev["version"] + 1) if prev else 1
    what = f"{'the Full Day PDF' if full else f'{len(listed)} hourly PDFs'}"
    if dry_run:
        return f"{iso}: would read version {version} from {what}"
    used, sections, counts = read_day(listed, VAR / "pdf" / iso / f"v{version}")
    reasons = gate.gate(counts)
    rows = debate_rows(sections, used, term, session, day, sitting_id=0)
    content = content_hash(rows)
    if prev is not None and prev["content_sha256"] == content:
        with engine.begin() as conn:
            keep_version(conn, prev["id"], listed, fp, full, rows)
        return (f"{iso}: the files changed but the text is the same as version {prev['version']} ({prev['state']}): "
                f"new file list stored, no new version")
    with engine.begin() as conn:
        if prev is not None and prev["state"] == "processing":
            retire.retire(conn, [prev["id"]], "replaced", note=f"replaced by version {version} before its stages ended")
        sitting = conn.execute(text("""
            INSERT INTO sittings (term, session, sitting_date, version, files, fingerprint, full_day, gate, state,
                                  content_sha256)
            VALUES (:t, :s, :d, :v, CAST(:f AS jsonb), :fp, :full, CAST(:g AS jsonb), :st, :c) RETURNING id"""),
            {"t": term, "s": session, "d": day, "v": version, "f": json.dumps(listed, ensure_ascii=False), "fp": fp,
             "full": full, "g": json.dumps({"counts": counts, "reasons": reasons}),
             "st": "failed_gate" if reasons else "processing", "c": content}).scalar()
        if reasons:
            return f"{iso}: version {version} from {what} FAILED the quality gate: {'; '.join(reasons)}"
        rows = [{**r, "sitting_id": sitting} for r in rows]
        if rows:
            conn.execute(INSERT_DEBATE, rows)
    return (f"{iso}: version {version} from {what}: {len(rows)} debates written "
            f"({counts['words']} words, {counts['turns']} turns)")


def keep_version(conn, sitting_id: int, listed: list[dict], fp: str, full: bool, rows: list[dict]) -> None:
    """Store the new file list of a version whose text did not change, and the new PDF addresses of its debates."""
    conn.execute(text("""UPDATE sittings SET files = CAST(:f AS jsonb), fingerprint = :fp, full_day = :full
                         WHERE id = :i"""),
                 {"f": json.dumps(listed, ensure_ascii=False), "fp": fp, "full": full, "i": sitting_id})
    if rows:
        conn.execute(text("UPDATE debates SET source_url = :source_url WHERE sitting_id = :sid AND section_no = :section_no"),
                     [{"source_url": r["source_url"], "sid": sitting_id, "section_no": r["section_no"]} for r in rows])


def save_errors(errors: list[str], dry_run: bool) -> None:
    """Replace the errors of the last run. With no error, the file is removed. A dry run changes nothing."""
    if dry_run:
        return
    if not errors:
        ERRORS_FILE.unlink(missing_ok=True)
        return
    ERRORS_FILE.parent.mkdir(parents=True, exist_ok=True)
    ERRORS_FILE.write_text("".join(f"{datetime.now():%Y-%m-%d %H:%M} {e}\n" for e in errors), encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--term", type=int, default=18)
    ap.add_argument("--date", help="read one day only, as dd/mm/yyyy")
    ap.add_argument("--dry-run", action="store_true", help="print what a run would read, and write nothing")
    args = ap.parse_args()
    cfg = config.load()
    log(cfg.describe())
    if not cfg.reads_pdf:
        return
    try:
        found = current_session(args.term)
    except Exception as exc:   # sansad.in does not answer: the rest of the nightly job must still run
        error = f"ERROR: the session list of term {args.term} failed: {type(exc).__name__}: {exc}. No day read tonight."
        log(error)
        save_errors([error], args.dry_run)
        return
    if found is None:
        save_errors([], args.dry_run)
        log(f"term {args.term} has no session with uncorrected PDFs")
        return
    session, dates = found
    days = sorted(d for d in dates if date.fromisoformat(d) >= cfg.pdf_from)
    if args.date:
        wanted = datetime.strptime(args.date, "%d/%m/%Y").date().isoformat()
        days = [d for d in days if d == wanted]
    log(f"session {session}: {len(days)} sitting days on or after {cfg.pdf_from.isoformat()}")
    engine = get_engine()
    errors = []
    for iso in days:
        try:
            log(fetch_day(engine, args.term, session, iso, args.dry_run))
        except Exception as exc:   # one day must not stop the other days
            errors.append(f"{iso}: ERROR {type(exc).__name__}: {exc}")
            log(errors[-1])
    save_errors(errors, args.dry_run)
    if errors:
        # The step ends with success, so that the HTML import and the other stages of the night still run.
        log(f"{len(errors)} days failed and will be read again on the next night")


if __name__ == "__main__":
    main()

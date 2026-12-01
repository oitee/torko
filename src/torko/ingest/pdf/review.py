"""The manual review of a provisional sitting: a report, name corrections, and the approval or the rejection.

    python -m torko.ingest.pdf.review --sitting 30/11/2026
    python -m torko.ingest.pdf.review --fix-name --sitting 30/11/2026 --label "श्री X (Y)" --person 1234 [--alias]
    python -m torko.ingest.pdf.review --fix-name --sitting 30/11/2026 --label "SHRI X" --person none
    python -m torko.ingest.pdf.review --approve --sitting 30/11/2026
    python -m torko.ingest.pdf.review --reject --sitting 30/11/2026 --note "the sections are wrong"

The commands work on the newest version of the day that has debates.

--sitting alone writes a report to var/results/pdf_review/: each speech of 50 or more words with its printed label,
the member that the job found, its words and its kind; the members with a stance on each bill; the labels with no
member; the turns with no label; and the notes of remarks that the Chair kept out of the record.

--fix-name records a correction in pipeline.provisional_name_decisions, keyed by the day and the label, so a new
version of the day keeps it. Then it sets the person of the turns of that label, and of the speeches whose own turns
have that label, in every version of the day that has debates. It does not parse the day again, so the speech ids,
the summaries, the tags, and the stances stay. Two speeches that now have the same person stay two speeches.
--person none records "this label names no person". --alias also adds the label to pipeline.label_aliases, so
later days name the label in the same way. Use it only when the label always names that member.

--approve publishes the version (promote.publish): the site shows it, and the older versions of the day are retired.
--reject retires the version: its debates are deleted, and its state becomes rejected.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime

from sqlalchemy import text

from torko.db.engine import get_engine
from torko.identity import label_aliases as la
from torko.identity.label_attribution import normalize_label
from torko.ingest.pdf import promote, retire
from torko.paths import results
from torko.web.pages.common import speech_kind

LIVE = ("processing", "awaiting_review", "published")
NOT_RECORDED = r"Not recorded|सम्मिलित नहीं किया गया|expunged"


def parse_day(value: str) -> date:
    return datetime.strptime(value, "%d/%m/%Y").date()


def newest_live(conn, day: date):
    """The newest version of the day that has debates, or None."""
    return conn.execute(text("""
        SELECT id, term, session, sitting_date, version, state, full_day FROM sittings
        WHERE sitting_date = :d AND state = ANY(:live) ORDER BY version DESC LIMIT 1"""),
        {"d": day, "live": list(LIVE)}).mappings().first()


# --- the report ---------------------------------------------------------------------------------------------------

def report(conn, sitting) -> str:
    sid = sitting["id"]
    speeches = conn.execute(text("""
        SELECT d.section_no, d.title, d.debate_type, s.id, s.word_count,
               (SELECT t.speaker_label FROM turns t WHERE t.speech_id = s.id ORDER BY t.seq LIMIT 1) AS label,
               p.name AS member, s.person_id
        FROM speeches s JOIN debates d ON d.id = s.debate_id LEFT JOIN persons p ON p.id = s.person_id
        WHERE d.sitting_id = :s AND s.word_count >= 50 ORDER BY d.section_no, s.seq_start"""), {"s": sid}).mappings().all()
    unnamed = conn.execute(text("""
        SELECT t.speaker_label, count(*) AS turns, sum(t.word_count) AS words
        FROM turns t JOIN debates d ON d.id = t.debate_id
        WHERE d.sitting_id = :s AND t.person_id IS NULL AND t.role_id IS NULL AND t.speaker_label IS NOT NULL
        GROUP BY 1 ORDER BY 3 DESC"""), {"s": sid}).mappings().all()
    no_label = conn.execute(text("""
        SELECT d.title, t.seq, t.word_count, left(t.text, 120) AS start FROM turns t JOIN debates d ON d.id = t.debate_id
        WHERE d.sitting_id = :s AND t.speaker_label IS NULL AND t.word_count >= 5 ORDER BY d.section_no, t.seq"""),
        {"s": sid}).mappings().all()
    stances = conn.execute(text("""
        SELECT b.name, b.year, ss.stance, p.name AS member, s.word_count
        FROM speech_stances ss JOIN speeches s ON s.id = ss.speech_id JOIN debates d ON d.id = s.debate_id
        JOIN bills b ON b.id = ss.bill_id LEFT JOIN persons p ON p.id = s.person_id
        WHERE d.sitting_id = :s ORDER BY b.name, ss.stance, p.name"""), {"s": sid}).mappings().all()
    notes = conn.execute(text("""
        SELECT d.title, t.speaker_label, regexp_count(t.text, :re) AS n FROM turns t JOIN debates d ON d.id = t.debate_id
        WHERE d.sitting_id = :s AND t.text ~ :re ORDER BY d.section_no, t.seq"""),
        {"s": sid, "re": NOT_RECORDED}).mappings().all()

    day = sitting["sitting_date"]
    out = [f"# Review of the sitting of {day:%d %B %Y}, version {sitting['version']} ({sitting['state']})", "",
           f"Read from {'the Full Day PDF' if sitting['full_day'] else 'hourly PDFs'}. "
           f"{len(speeches)} speeches of 50 or more words.", "",
           "Fix a name: `python -m torko.ingest.pdf.review --fix-name --sitting "
           f"{day:%d/%m/%Y} --label \"<label>\" --person <id or none>`", "",
           "## Speeches", "", "| Section | Label | Member found | Words | Kind |", "|---|---|---|---|---|"]
    for r in speeches:
        member = f"{r['member']} ({r['person_id']})" if r["member"] else "**no member**"
        out.append(f"| {r['section_no']} {(r['title'] or '(start of the day)')[:50]} | {r['label'] or '**no label**'} "
                   f"| {member} | {r['word_count']} | {speech_kind(r['debate_type'])} |")
    out += ["", "## Labels with no member", ""]
    out += [f"- {r['speaker_label']}: {r['turns']} turns, {r['words']} words" for r in unnamed] or ["None."]
    out += ["", "## Turns with no label (5 or more words)", ""]
    out += [f"- {(r['title'] or '(start)')[:50]}, turn {r['seq']}, {r['word_count']} words: {r['start']}"
            for r in no_label] or ["None."]
    out += ["", "## Stances on bills", ""]
    out += [f"- {r['name']} ({r['year']}): {r['stance']}, {r['member'] or 'no member'}, {r['word_count']} words"
            for r in stances] or ["None."]
    out += ["", "## Remarks kept out of the record", "",
            "Check that no such remark is in the text as normal words. Reject the sitting if it is."]
    out += [f"- {(r['title'] or '(start)')[:50]}, {r['speaker_label'] or 'no label'}: {r['n']} notes" for r in notes] \
        or ["None."]
    return "\n".join(out) + "\n"


# --- the name corrections -----------------------------------------------------------------------------------------

def record_decision(conn, term: int, day: date, label: str, person_id: int | None, note: str | None) -> str:
    key = normalize_label(label)
    if not key:
        raise SystemExit("the label is empty")
    conn.execute(text("""
        INSERT INTO provisional_name_decisions (term, sitting_date, label, person_id, note)
        VALUES (:t, :d, :l, :p, :n)
        ON CONFLICT (term, sitting_date, label) DO UPDATE
        SET person_id = EXCLUDED.person_id, note = EXCLUDED.note, decided_at = now()"""),
        {"t": term, "d": day, "l": key, "p": person_id, "n": note})
    return key


def apply_decision(conn, day: date, key: str, person_id: int | None) -> tuple[int, int]:
    """Set the person of the turns of the label, and of the speeches whose own turns have the label, in each live
    version of the day. Returns (turns, speeches) changed."""
    turns = conn.execute(text("""
        SELECT t.id, t.speaker_label, t.speech_id FROM turns t JOIN debates d ON d.id = t.debate_id
        JOIN sittings s ON s.id = d.sitting_id
        WHERE s.sitting_date = :d AND s.state = ANY(:live) AND t.speaker_label IS NOT NULL"""),
        {"d": day, "live": list(LIVE)}).mappings().all()
    hit = [t for t in turns if normalize_label(t["speaker_label"]) == key]
    if not hit:
        return 0, 0
    conn.execute(text("UPDATE turns SET person_id = :p, name_source = 'review' WHERE id = ANY(:ids)"),
                 {"p": person_id, "ids": [t["id"] for t in hit]})
    speech_ids = sorted({t["speech_id"] for t in hit if t["speech_id"]})
    if speech_ids:
        conn.execute(text("UPDATE speeches SET person_id = :p WHERE id = ANY(:ids)"), {"p": person_id, "ids": speech_ids})
    return len(hit), len(speech_ids)


def add_alias(conn, term: int, key: str, person_id: int, day: date) -> int:
    """Add the label to pipeline.label_aliases with the checks of that table. Returns the count of new rows."""
    names = dict(conn.execute(text(la.NAMES)).all())
    terms = {r[0] for r in conn.execute(text("SELECT number FROM lok_sabhas"))}
    have = {(r.loksabha, r.speaker_label): r.person_id
            for r in conn.execute(text("SELECT loksabha, speaker_label, person_id FROM label_aliases"))}
    rows = [{"loksabha": term, "speaker_label": key, "person_id": person_id, "member_name": names.get(person_id, ""),
             "basis": "name_and_constituency" if key.endswith(")") else "name",
             "source": f"manual review of the provisional sitting of {day.isoformat()}; {date.today().isoformat()}"}]
    la.check_rows(rows, terms, names)
    add = la.new_rows(rows, have)
    if add:
        conn.execute(text("""INSERT INTO label_aliases (loksabha, speaker_label, person_id, basis, source)
                             VALUES (:loksabha, :speaker_label, :person_id, :basis, :source)"""), add)
    return len(add)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sitting", required=True, help="the day, as dd/mm/yyyy")
    act = ap.add_mutually_exclusive_group()
    act.add_argument("--fix-name", action="store_true")
    act.add_argument("--approve", action="store_true")
    act.add_argument("--reject", action="store_true")
    ap.add_argument("--label", help="with --fix-name: the label as the report prints it")
    ap.add_argument("--person", help="with --fix-name: a person id, or none")
    ap.add_argument("--alias", action="store_true", help="with --fix-name: also add the label to label_aliases")
    ap.add_argument("--note", help="a note for the record")
    args = ap.parse_args()
    day = parse_day(args.sitting)
    with get_engine().begin() as conn:
        sitting = newest_live(conn, day)
        if sitting is None:
            raise SystemExit(f"{day} has no provisional version with debates")
        if args.fix_name:
            if not args.label or not args.person:
                raise SystemExit("--fix-name needs --label and --person")
            person = None if args.person.lower() == "none" else int(args.person)
            if person is not None and not conn.execute(text("SELECT 1 FROM persons WHERE id = :p"), {"p": person}).scalar():
                raise SystemExit(f"no person {person}")
            if args.alias and person is None:
                raise SystemExit("--alias needs a person, not none")
            key = record_decision(conn, sitting["term"], day, args.label, person, args.note)
            turns, speeches = apply_decision(conn, day, key, person)
            added = add_alias(conn, sitting["term"], key, person, day) if args.alias else 0
            print(f"{key!r} -> {person}: {turns} turns and {speeches} speeches changed"
                  f"{f', {added} label alias added' if args.alias else ''}.", flush=True)
        elif args.approve:
            if sitting["state"] != "awaiting_review":
                raise SystemExit(f"version {sitting['version']} is {sitting['state']}, not awaiting_review")
            retired = promote.publish(conn, sitting["id"], note=args.note or "approved in the manual review")
            print(f"version {sitting['version']} of {day} is published. Older versions retired: "
                  f"{retired.get('debates', 0)} debates.", flush=True)
        elif args.reject:
            deleted = retire.retire(conn, [sitting["id"]], "rejected", note=args.note or "rejected in the manual review")
            print(f"version {sitting['version']} of {day} is rejected: {deleted['debates']} debates and "
                  f"{deleted['speeches']} speeches deleted.", flush=True)
        else:
            path = results("pdf_review") / f"{day.isoformat()}_v{sitting['version']}.md"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(report(conn, sitting), encoding="utf-8")
            print(f"report: {path}", flush=True)
            return
    if args.approve or args.reject:
        print("Run the stage `published` (make published) so that the built views and the cache follow.", flush=True)


if __name__ == "__main__":
    main()

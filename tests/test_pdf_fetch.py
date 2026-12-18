"""The daily fetch of the PDF path: the flags, the versions of a day, retire, promote, and the report.

src/torko/ingest/pdf/config.py, files.py, fetch_sittings.py, retire.py, promote.py, report.py. No network: the
sansad.in answers are mocked. The database tests run inside one transaction and roll it back.
"""
import json
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import text

from torko.ingest.debate_fetch import split_by_speaker
from torko.ingest.pdf import config, fetch_sittings, files, layout, promote, report, retire

DATA = Path(__file__).parent / "data" / "pdf"


@pytest.fixture(autouse=True)
def errors_file(monkeypatch, tmp_path):
    """No test writes the errors file of the real runs."""
    monkeypatch.setattr(fetch_sittings, "ERRORS_FILE", tmp_path / "fetch_errors.txt")


# --- the flags ----------------------------------------------------------------------------------------------------

def test_the_default_mode_is_html_and_reads_no_pdf():
    cfg = config.load({})
    assert (cfg.source, cfg.reads_pdf, cfg.review) == ("html", False, True)


def test_the_mode_pdf_needs_a_first_date():
    with pytest.raises(config.ConfigError, match="TORKO_PDF_FROM"):
        config.load({"TORKO_DAILY_SOURCE": "pdf"})
    cfg = config.load({"TORKO_DAILY_SOURCE": "pdf", "TORKO_PDF_FROM": "2026-11-30"})
    assert cfg.reads_pdf and cfg.pdf_from == date(2026, 11, 30)


@pytest.mark.parametrize("review, expected", [("on", True), ("off", False), ("OFF", False), (None, True)])
def test_the_review_flag(review, expected):
    env = {"TORKO_PDF_REVIEW": review} if review else {}
    assert config.load(env).review is expected


@pytest.mark.parametrize("env", [{"TORKO_DAILY_SOURCE": "both"}, {"TORKO_PDF_REVIEW": "maybe"},
                                 {"TORKO_PDF_FROM": "30/11/2026"}])
def test_a_wrong_value_stops_the_job(env):
    with pytest.raises(config.ConfigError):
        config.load(env)


def test_the_mode_html_reads_no_pdf(monkeypatch):
    monkeypatch.setattr(config, "load", lambda: config.PdfConfig("html", None, True))
    monkeypatch.setattr(files, "session_dates", lambda *a: pytest.fail("the mode html must ask sansad.in nothing"))
    monkeypatch.setattr("sys.argv", ["fetch_sittings"])
    fetch_sittings.main()


# --- the file list ------------------------------------------------------------------------------------------------

def test_the_hourly_files_are_read_in_time_order_with_the_hours_after_midnight_last():
    listed = json.loads((DATA / "files_2026-11-30_on_2026-12-01.json").read_text())
    names = [f["fileName"] for f in files.day_files(list(reversed(listed)))]
    assert names[0] == "11:00AM to 12:00PM"
    assert names[-2:] == ["11:00PM to 12:00AM", "12:00AM to 1:00AM"]


def test_a_full_day_pdf_is_read_alone():
    listed = json.loads((DATA / "files_2026-08-12.json").read_text())
    assert [f["fileName"] for f in files.day_files(listed)] == ["Full Day"]


def listed(*rows):
    return [{"name": n, "url": u, "size": s} for n, u, s in rows]


def test_the_fingerprint_changes_with_a_new_file_a_new_size_or_a_new_address_but_not_with_the_order():
    base = listed(("11:00AM to 12:00PM", "u1", 100), ("12:00PM to 1:00PM", "u2", 200))
    fp = files.fingerprint(base)
    assert files.fingerprint(list(reversed(base))) == fp
    assert files.fingerprint(base + listed(("Full Day", "u3", 900))) != fp
    assert files.fingerprint(listed(("11:00AM to 12:00PM", "u1", 101), ("12:00PM to 1:00PM", "u2", 200))) != fp
    assert files.fingerprint(listed(("11:00AM to 12:00PM", "u9", 100), ("12:00PM to 1:00PM", "u2", 200))) != fp


def test_with_sizes_asks_the_size_of_each_file():
    raw = [{"fileName": " Full Day ", "fileUrl": "u1"}]
    assert files.with_sizes(raw, size=lambda url: 42) == [{"name": "Full Day", "url": "u1", "size": 42}]


# --- the read of several files ------------------------------------------------------------------------------------

def line(text_, y, x=72.0, bold=False, lead=""):
    return {"text": text_, "x": x, "y": y, "size": 12.0, "lead": lead, "all_bold": bold}


def test_a_turn_goes_on_into_the_next_hourly_file_and_each_file_starts_after_its_header():
    pages = [
        {"file": 0, "page": 1, "dev_mapped": 0, "dev_unmapped": 0, "lines": [
            line("30-11-2026 RCP Uncorrected / Not for publication 1", 20),
            line("PAPERS LAID ON THE TABLE", 60, x=150, bold=True, lead="PAPERS LAID ON THE TABLE"),
            line("SHRI A (B): The first part.", 100)]},
        {"file": 1, "page": 1, "dev_mapped": 0, "dev_unmapped": 0, "lines": [
            line("30-11-2026 RCP Uncorrected / Not for publication 2", 20),
            line("The second part.", 100)]},
    ]
    sections, stats = layout.build_sections(pages)
    assert stats["front_matter_pages"] == 0
    assert sections == [{"title": "PAPERS LAID ON THE TABLE", "start_page": 1, "pdf_file": 0, "pdf_page": 1,
                         "turns": [{"label": "SHRI A (B)", "text": "The first part.\n\nThe second part."}]}]


# --- the debates of one read --------------------------------------------------------------------------------------

SECTIONS = [
    {"title": "(start of the day)", "start_page": None, "turns": [{"label": None, "text": "The House met."}]},
    {"title": "(प्रश्न 81)", "start_page": 1, "pdf_file": 0, "pdf_page": 1,
     "turns": [{"label": "SHRI A (B)", "text": "A question."}]},
    {"title": "TRIBUNALS REFORMS BILL", "start_page": 5, "pdf_file": 1, "pdf_page": 3,
     "turns": [{"label": "SHRI C (D)", "text": "First <para>.\n\nSecond para."}]},
]
USED = [{"name": "11:00AM to 12:00PM", "url": "https://x/1", "size": 1},
        {"name": "12:00PM to 1:00PM", "url": "https://x/2", "size": 2}]


def test_question_hour_is_not_written_and_the_section_numbers_stay():
    rows = fetch_sittings.debate_rows(SECTIONS, USED, 18, 8, date(2026, 11, 30), sitting_id=7)
    assert [r["section_no"] for r in rows] == [1, 3]
    bill = rows[1]
    assert (bill["debate_type"], bill["title"], bill["sitting_id"]) == ("GOVERNMENT BILLS", "TRIBUNALS REFORMS BILL", 7)
    assert bill["source_url"] == "https://x/2#page=3"
    assert rows[0]["title"] is None


def test_the_clauses_go_to_the_end_of_the_debate_of_their_bill_and_their_titles_are_no_words_of_a_speaker():
    def sec(title, label, words):
        return {"title": title, "start_page": 1, "turns": [{"label": label, "text": words}]}
    sections = [sec("TRIBUNALS REFORMS BILL", "SHRI C (D)", "I oppose."), sec("VOTING NOTICE", "SECRETARY-GENERAL", "Vote."),
                sec("खंड 2", "HON. SPEAKER", "The question is."), sec("Clause 3", "SHRI E (F)", "I move.")]
    rows = fetch_sittings.debate_rows(sections, USED, 18, 8, date(2026, 12, 1), sitting_id=7)
    assert [(r["section_no"], r["title"]) for r in rows] == [(1, "TRIBUNALS REFORMS BILL"), (2, "VOTING NOTICE")]
    turns = [(s.get("speakerLabel"), s["text"].strip()) for s in split_by_speaker(rows[0]["raw_html"], [], [])
             if s.get("speakerLabel")]
    assert turns == [("SHRI C (D)", "I oppose."), ("HON. SPEAKER", "The question is."), ("SHRI E (F)", "I move.")]


def test_the_parser_reads_the_simple_html_with_the_labels_of_the_pdf():
    body = fetch_sittings.simple_html(SECTIONS[2])
    assert "&lt;para&gt;" in body
    segments = split_by_speaker(body, [], [])
    labelled = [s for s in segments if s.get("speakerLabel")]
    assert [s["speakerLabel"] for s in labelled] == ["SHRI C (D)"]
    assert "Second para." in labelled[0]["text"]


# --- the database: versions, retire, promote ----------------------------------------------------------------------

@pytest.fixture
def conn():
    from torko.db.engine import get_engine
    try:
        c = get_engine().connect()
    except Exception as exc:  # no database on this machine
        pytest.skip(f"no database: {exc!s:.80}")
    trans = c.begin()
    if not c.execute(text("SELECT 1 FROM information_schema.columns WHERE table_name = 'sittings' "
                          "AND column_name = 'tokens'")).scalar():
        trans.rollback()
        c.close()
        pytest.skip("the database does not have app.sittings.tokens: run db/init/24-provisional-sittings.sql")
    yield c
    trans.rollback()
    c.close()


class OneConnection:
    """An engine for fetch_day that gives the test connection, with a savepoint for each begin()."""

    def __init__(self, conn):
        self.conn = conn

    @contextmanager
    def connect(self):
        yield self.conn

    @contextmanager
    def begin(self):
        nested = self.conn.begin_nested()
        try:
            yield self.conn
        except Exception:
            nested.rollback()
            raise
        nested.commit()


DAY = "2099-03-01"
GOOD = {"pages": 2, "front_matter_pages": 0, "sections": 3, "turns": 3, "labelled_turns": 3, "unlabelled_turns": 0,
        "words": 500, "distinct_labels": 2, "dev_mapped": 0, "dev_unmapped": 0, "median_line_gap": 20.0}


@pytest.fixture
def sansad(monkeypatch):
    """A mocked sansad.in: the test sets state["files"] and state["counts"]."""
    state = {"files": [{"fileName": "11:00AM to 12:00PM", "fileUrl": "https://x/1"}], "sizes": {"https://x/1": 10},
             "counts": dict(GOOD), "reads": 0, "sections": SECTIONS}
    monkeypatch.setattr(files, "file_list", lambda *a: state["files"])
    monkeypatch.setattr(files, "file_size", lambda url: state["sizes"][url])
    monkeypatch.setattr(files, "with_sizes", lambda fl, size=None: [
        {"name": f["fileName"], "url": f["fileUrl"], "size": state["sizes"][f["fileUrl"]]} for f in fl])

    def read_day(listed_, folder):
        state["reads"] += 1
        one_file = [{**sec, "pdf_file": 0} if "pdf_file" in sec else sec for sec in state["sections"]]
        return listed_, one_file, state["counts"]
    monkeypatch.setattr(fetch_sittings, "read_day", read_day)
    return state


def versions(conn):
    return [tuple(r) for r in conn.execute(text("""
        SELECT s.version, s.state, (SELECT count(*) FROM debates d WHERE d.sitting_id = s.id)
        FROM sittings s WHERE s.sitting_date = :d ORDER BY s.version"""), {"d": DAY})]


def test_a_new_day_is_read_and_a_second_run_adds_nothing(conn, sansad):
    engine = OneConnection(conn)
    assert "version 1 from 1 hourly PDFs: 2 debates written" in fetch_sittings.fetch_day(engine, 18, 99, DAY)
    assert "no change since version 1" in fetch_sittings.fetch_day(engine, 18, 99, DAY)
    assert sansad["reads"] == 1
    assert versions(conn) == [(1, "processing", 2)]


def test_a_changed_file_list_gives_a_new_version_and_retires_a_version_that_is_still_processing(conn, sansad):
    engine = OneConnection(conn)
    fetch_sittings.fetch_day(engine, 18, 99, DAY)
    sansad["sizes"]["https://x/1"] = 11                       # the same file, with a new size and a new text
    sansad["sections"] = SECTIONS + [{"title": "PAPERS LAID ON THE TABLE", "start_page": 9,
                                      "turns": [{"label": "SHRI E (F)", "text": "I lay the papers."}]}]
    assert "version 2" in fetch_sittings.fetch_day(engine, 18, 99, DAY)
    assert versions(conn) == [(1, "replaced", 0), (2, "processing", 3)]


def test_a_published_version_stays_on_the_site_until_the_new_version_is_published(conn, sansad):
    engine = OneConnection(conn)
    fetch_sittings.fetch_day(engine, 18, 99, DAY)
    conn.execute(text("UPDATE sittings SET state = 'published' WHERE sitting_date = :d"), {"d": DAY})
    sansad["files"].append({"fileName": "Full Day", "fileUrl": "https://x/9"})
    sansad["sizes"]["https://x/9"] = 99
    sansad["sections"] = [SECTIONS[0], SECTIONS[2]]
    assert "version 2 from the Full Day PDF" in fetch_sittings.fetch_day(engine, 18, 99, DAY)
    assert versions(conn) == [(1, "published", 2), (2, "processing", 2)]
    new = conn.execute(text("SELECT id FROM sittings WHERE sitting_date = :d AND version = 2"), {"d": DAY}).scalar()
    promote.publish(conn, new)
    assert versions(conn) == [(1, "replaced", 0), (2, "published", 2)]


def test_new_files_with_the_same_text_keep_the_version_and_store_the_new_addresses(conn, sansad):
    engine = OneConnection(conn)
    fetch_sittings.fetch_day(engine, 18, 99, DAY)
    conn.execute(text("UPDATE sittings SET state = 'published' WHERE sitting_date = :d"), {"d": DAY})
    sansad["files"] = [{"fileName": "11:00AM to 12:00PM", "fileUrl": "https://x/1-new"}]   # a new address
    sansad["sizes"]["https://x/1-new"] = 12                                                 # and a new size
    line_ = fetch_sittings.fetch_day(engine, 18, 99, DAY)
    assert "the text is the same as version 1 (published)" in line_
    assert sansad["reads"] == 2
    assert versions(conn) == [(1, "published", 2)]
    urls = set(conn.execute(text("SELECT d.source_url FROM debates d JOIN sittings s ON s.id = d.sitting_id "
                                 "WHERE s.sitting_date = :d"), {"d": DAY}).scalars())
    assert urls == {"https://x/1-new#page=1", "https://x/1-new#page=3"}
    assert "no change since version 1" in fetch_sittings.fetch_day(engine, 18, 99, DAY)   # the new fingerprint is stored


def test_the_content_hash_reads_the_text_and_not_the_file_address():
    rows = fetch_sittings.debate_rows(SECTIONS, USED, 18, 8, date(2026, 11, 30), sitting_id=1)
    moved = fetch_sittings.debate_rows(SECTIONS, [{**u, "url": u["url"] + "-new"} for u in USED], 18, 8,
                                       date(2026, 11, 30), sitting_id=2)
    assert fetch_sittings.content_hash(rows) == fetch_sittings.content_hash(moved)
    other = [{**SECTIONS[2], "turns": [{"label": "SHRI C (D)", "text": "Other words."}]}]
    assert fetch_sittings.content_hash(fetch_sittings.debate_rows(other, USED, 18, 8, date(2026, 11, 30), 1)) != \
        fetch_sittings.content_hash(rows)


def test_an_error_of_one_day_goes_to_the_log_and_the_step_ends_with_success(monkeypatch, capsys):
    monkeypatch.setattr(config, "load", lambda: config.PdfConfig("pdf", date(2026, 11, 30), True))
    monkeypatch.setattr(fetch_sittings, "current_session", lambda term: (8, ["2026-12-01", "2026-11-30"]))
    monkeypatch.setattr(fetch_sittings, "get_engine", lambda: None)

    def fetch_day(engine, term, session, iso, dry_run=False):
        if iso == "2026-11-30":
            raise ConnectionError("the size request failed")
        return f"{iso}: no change"
    monkeypatch.setattr(fetch_sittings, "fetch_day", fetch_day)
    monkeypatch.setattr("sys.argv", ["fetch_sittings"])
    fetch_sittings.main()                       # no SystemExit
    out = capsys.readouterr().out
    assert "2026-11-30: ERROR ConnectionError: the size request failed" in out
    assert "2026-12-01: no change" in out
    assert "1 days failed and will be read again on the next night" in out
    cfg = config.PdfConfig("pdf", date(2026, 11, 30), True)
    assert "2026-11-30: ERROR ConnectionError" in "\n".join(report.report_lines(cfg, [], None, report.fetch_errors()))
    monkeypatch.setattr(fetch_sittings, "fetch_day", lambda *a: "no change")
    fetch_sittings.main()                       # a good run removes the errors of the run before it
    assert report.fetch_errors() == []


def test_a_failed_session_list_reads_no_day_and_ends_with_success(monkeypatch, capsys):
    monkeypatch.setattr(config, "load", lambda: config.PdfConfig("pdf", date(2026, 11, 30), True))

    def down(term):
        raise TimeoutError("sansad.in did not answer")
    monkeypatch.setattr(fetch_sittings, "current_session", down)
    monkeypatch.setattr("sys.argv", ["fetch_sittings"])
    fetch_sittings.main()
    assert "ERROR: the session list of term 18 failed" in capsys.readouterr().out
    assert "session list of term 18" in report.fetch_errors()[0]


def test_a_day_that_fails_the_gate_gets_no_debate(conn, sansad):
    sansad["counts"] = {**GOOD, "words": 10}
    line_ = fetch_sittings.fetch_day(OneConnection(conn), 18, 99, DAY)
    assert "FAILED the quality gate" in line_
    assert versions(conn) == [(1, "failed_gate", 0)]


def test_a_day_with_html_debates_is_never_read(conn, sansad):
    conn.execute(text("""
        INSERT INTO debates (loksabha, session, dbslno, raw_html, mp_list_raw, source_url, raw_html_sha256, debate_date)
        VALUES (18, 99, -21, '', '[]', 'x', repeat('0', 64), :d)"""), {"d": DAY})
    assert "has HTML debates" in fetch_sittings.fetch_day(OneConnection(conn), 18, 99, DAY)
    assert sansad["reads"] == 0


def add_answers(conn, debate_id: int) -> int:
    """A speech of the debate with a turn, a summary, a tag candidate, a stance, and a bill link."""
    speech = conn.execute(text("""
        INSERT INTO speeches (debate_id, seq_start, seq_end, turn_count, interruption_count, word_count, char_count)
        VALUES (:d, 0, 0, 1, 0, 100, 500) RETURNING id"""), {"d": debate_id}).scalar()
    conn.execute(text("INSERT INTO turns (debate_id, seq, text, word_count, char_count, speech_id) "
                      "VALUES (:d, 0, 'x', 100, 500, :s)"), {"d": debate_id, "s": speech})
    model = conn.execute(text("SELECT id FROM models ORDER BY id LIMIT 1")).scalar()
    ext = conn.execute(text("""
        INSERT INTO speech_extractions (speech_id, prompt_version, summary, model_id, tokens)
        VALUES (:s, 'v0', 'A summary.', :m, '{"input": 1000, "output": 50}') RETURNING id"""),
        {"s": speech, "m": model}).scalar()
    conn.execute(text("""
        INSERT INTO speech_items (extraction_id, speech_id, list, position, name, type, mention, mention_found)
        VALUES (:e, :s, 'topic', 1, 'x', 'topic', 'x', true)"""), {"e": ext, "s": speech})
    bill = conn.execute(text("INSERT INTO bills (name, year, loksabha, bill_key) VALUES ('T Bill', 2099, 18, "
                             "'t-bill-2099-ls18') RETURNING id")).scalar()
    conn.execute(text("""
        INSERT INTO speech_stances (speech_id, bill_id, question_version, model, state_source, stance_p, stance,
                                    reasons_p, on_bill_p, tokens)
        VALUES (:s, :b, 'v0', 't', 'speech', '{1,0,0,0}', 'for', '{0}', '{0}', 300)"""), {"s": speech, "b": bill})
    return speech


def test_retire_leaves_no_row_that_points_to_a_deleted_debate_or_speech_and_keeps_the_tokens(conn, sansad):
    fetch_sittings.fetch_day(OneConnection(conn), 18, 99, DAY)
    sitting = conn.execute(text("SELECT id FROM sittings WHERE sitting_date = :d"), {"d": DAY}).scalar()
    debate = conn.execute(text("SELECT min(id) FROM debates WHERE sitting_id = :s"), {"s": sitting}).scalar()
    speech = add_answers(conn, debate)
    assert retire.counts(conn, [sitting])["summaries"] == 1
    deleted = retire.retire(conn, [sitting], "rejected")
    assert deleted["debates"] == 2 and deleted["stances"] == 1
    for table, column, value in [("debates", "sitting_id", sitting), ("speeches", "id", speech),
                                 ("turns", "speech_id", speech), ("speech_extractions", "speech_id", speech),
                                 ("speech_items", "speech_id", speech), ("speech_stances", "speech_id", speech)]:
        assert conn.execute(text(f"SELECT count(*) FROM {table} WHERE {column} = :v"), {"v": value}).scalar() == 0
    tokens = conn.execute(text("SELECT tokens FROM sittings WHERE id = :s"), {"s": sitting}).scalar()
    assert (tokens["summary_input"], tokens["summary_output"], tokens["stances_input"]) == (1000, 50, 300)
    assert conn.execute(text("SELECT count(*) FROM bills WHERE bill_key = 't-bill-2099-ls18'")).scalar() == 1


def test_promote_takes_only_a_sitting_whose_debates_reached_the_stage_stances(conn, sansad):
    fetch_sittings.fetch_day(OneConnection(conn), 18, 99, DAY)
    sitting = conn.execute(text("SELECT id FROM sittings WHERE sitting_date = :d"), {"d": DAY}).scalar()
    run = conn.execute(text("INSERT INTO update_runs DEFAULT VALUES RETURNING id")).scalar()
    conn.execute(text("""INSERT INTO debate_update_status (debate_id, run_id, status)
                         SELECT id, :r, 'tagged' FROM debates WHERE sitting_id = :s"""), {"r": run, "s": sitting})
    assert sitting not in promote.done_sittings(conn)
    conn.execute(text("UPDATE debate_update_status SET status = 'stances' WHERE debate_id IN "
                      "(SELECT id FROM debates WHERE sitting_id = :s)"), {"s": sitting})
    assert sitting in promote.done_sittings(conn)
    promote.to_review(conn, sitting)
    assert versions(conn) == [(1, "awaiting_review", 2)]


# --- the report ---------------------------------------------------------------------------------------------------

def test_the_report_names_the_mode_and_the_sittings_that_wait_for_review():
    cfg = config.PdfConfig("pdf", date(2026, 11, 30), True)
    rows = [{"sitting_date": date(2026, 11, 30), "version": 2, "state": "awaiting_review", "full_day": False,
             "n_files": 14, "gate": {}},
            {"sitting_date": date(2026, 12, 1), "version": 1, "state": "failed_gate", "full_day": True,
             "n_files": 1, "gate": {"reasons": ["no section"]}}]
    lines = "\n".join(report.report_lines(cfg, rows, {"summary_input": 1234}))
    assert "mode pdf" in lines and "review on" in lines
    assert "--sitting 30/11/2026" in lines
    assert "FAILED the quality gate: 1" in lines and "no section" in lines
    assert "2026-11-30 (14 files)" in lines
    assert "summary_input 1,234" in lines


def test_the_report_in_the_mode_html():
    assert report.report_lines(config.load({}), [], None) == [
        "PDF path: mode html: the daily job reads no PDF", "sittings that wait for your review: 0"]


def test_a_day_listed_under_another_session_number_is_the_same_day(conn, sansad):
    """sansad.in listed 3 December 2026 under session 9 for one night, then under session 8 again. The same text
    must not give a second version, because each version repeats the paid stages."""
    engine = OneConnection(conn)
    fetch_sittings.fetch_day(engine, 18, 98, DAY)
    sansad["files"] = [{"fileName": "11:00AM to 12:00PM", "fileUrl": "https://x/1"},
                       {"fileName": "12:00PM to 01:00PM", "fileUrl": "https://x/2"}]   # a new list, the same text
    sansad["sizes"]["https://x/2"] = 5
    assert "the text is the same as version 1" in fetch_sittings.fetch_day(engine, 18, 99, DAY)
    assert versions(conn) == [(1, "processing", 2)]


def test_publish_retires_an_older_version_of_the_day_under_another_session_number(conn, sansad):
    engine = OneConnection(conn)
    fetch_sittings.fetch_day(engine, 18, 98, DAY)
    conn.execute(text("UPDATE sittings SET state = 'awaiting_review' WHERE sitting_date = :d"), {"d": DAY})
    sansad["sizes"]["https://x/1"] = 11
    sansad["sections"] = [SECTIONS[0]]
    assert "version 2" in fetch_sittings.fetch_day(engine, 18, 99, DAY)
    new = conn.execute(text("SELECT id FROM sittings WHERE sitting_date = :d AND version = 2"), {"d": DAY}).scalar()
    promote.publish(conn, new)
    assert versions(conn) == [(1, "replaced", 0), (2, "published", 1)]

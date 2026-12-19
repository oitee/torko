"""The swap of a day to its corrected HTML text: src/torko/ingest/pdf/corrected.py, the review rule of
populate_turns.review_person, and the two settings of config.py. No network. The database tests roll back."""
import json
from datetime import date

import pytest
from sqlalchemy import text

from torko.ingest import populate_turns
from torko.ingest.pdf import config, corrected
from tests.test_pdf_fetch import OneConnection, conn, errors_file  # noqa: F401  (pytest fixtures)

DAY = date(2099, 3, 1)


def rec(dbslno, day="01/03/2099", session=99):
    return {"session": str(session), "dbSlno": str(dbslno), "debateDate": day, "debateTitle": f"DEBATE {dbslno}"}


# --- the file of held debates --------------------------------------------------------------------------------------

def test_a_new_day_starts_its_wait_today():
    state = corrected.update_held({}, 18, [rec(2), rec(1)], date(2099, 3, 10))
    entry = state["2099-03-01"]
    assert entry["first_seen"] == entry["changed"] == "2099-03-10"
    assert [corrected.key_of(r) for r in entry["records"]] == [[99, 1], [99, 2]]


def test_the_same_debates_keep_the_wait_and_a_new_debate_starts_it_again():
    state = corrected.update_held({}, 18, [rec(1)], date(2099, 3, 10))
    same = corrected.update_held(state, 18, [rec(1)], date(2099, 3, 12))
    assert same["2099-03-01"]["changed"] == "2099-03-10"
    more = corrected.update_held(same, 18, [rec(1), rec(2)], date(2099, 3, 13))
    assert more["2099-03-01"]["changed"] == "2099-03-13"
    assert more["2099-03-01"]["first_seen"] == "2099-03-10"


def test_a_day_with_no_held_record_leaves_the_file_and_another_term_stays():
    state = {"2099-02-01": {"term": 17, "records": [], "first_seen": "2099-02-02", "changed": "2099-02-02"}}
    state = corrected.update_held(state, 18, [rec(1)], date(2099, 3, 10))
    state = corrected.update_held(state, 18, [], date(2099, 3, 11))
    assert list(state) == ["2099-02-01"]


def test_a_day_is_ready_after_the_wait_and_the_report_says_so():
    state = corrected.update_held({}, 18, [rec(1), rec(2)], date(2099, 3, 10))
    assert corrected.ready_days(state, date(2099, 3, 16), 7) == []
    assert corrected.ready_days(state, date(2099, 3, 17), 7) == ["2099-03-01"]
    assert corrected.status_lines(state, date(2099, 3, 12), 7) == [
        "2099-03-01: 2 corrected debates on sansad.in, unchanged for 2 of 7 days"]
    assert "READY" in corrected.status_lines(state, date(2099, 3, 17), 7)[0]


def test_the_file_is_written_and_read_again(tmp_path):
    path = tmp_path / "held.json"
    state = corrected.update_held({}, 18, [rec(1)], date(2099, 3, 10))
    corrected.write_held(state, path)
    assert corrected.read_held(path) == json.loads(json.dumps(state))
    assert corrected.read_held(tmp_path / "missing.json") == {}


# --- the settings ---------------------------------------------------------------------------------------------------

def test_the_swap_is_off_by_default_and_waits_4_days():
    cfg = config.load({})
    assert (cfg.corrected_swap, cfg.corrected_wait_days) == (False, 4)
    cfg = config.load({"TORKO_CORRECTED_SWAP": "auto", "TORKO_CORRECTED_WAIT_DAYS": "3"})
    assert (cfg.corrected_swap, cfg.corrected_wait_days) == (True, 3)


@pytest.mark.parametrize("env", [{"TORKO_CORRECTED_SWAP": "yes"}, {"TORKO_CORRECTED_WAIT_DAYS": "0"},
                                 {"TORKO_CORRECTED_WAIT_DAYS": "a week"}])
def test_a_wrong_swap_setting_stops_the_job(env):
    with pytest.raises(config.ConfigError):
        config.load(env)


# --- the review rule of the parse -----------------------------------------------------------------------------------

KEY = (18, DAY, "shri a (b)")


def test_the_review_has_the_last_word_on_the_uncorrected_text():
    assert populate_turns.review_person("uncorrected", 5, "parser", KEY, {KEY: 7}) == (7, "review")
    assert populate_turns.review_person("uncorrected", 5, "parser", KEY, {KEY: None}) == (None, "review")


def test_the_review_fills_only_an_unlinked_label_of_the_corrected_text():
    assert populate_turns.review_person("html", None, None, KEY, {KEY: 7}) == (7, "review")
    assert populate_turns.review_person("html", 5, "mpcode", KEY, {KEY: 7}) == (5, "mpcode")
    assert populate_turns.review_person("html", None, None, KEY, {KEY: None}) == (None, None)
    assert populate_turns.review_person("html", None, None, KEY, {}) == (None, None)


# --- the swap in the database ---------------------------------------------------------------------------------------

def provisional_day(conn, state="published"):
    """One provisional sitting of DAY with one debate, inside the test transaction."""
    sitting = conn.execute(text("""
        INSERT INTO sittings (term, session, sitting_date, version, files, fingerprint, full_day, state)
        VALUES (18, 99, :d, 1, '[]', repeat('a', 64), true, :st) RETURNING id"""), {"d": DAY, "st": state}).scalar()
    conn.execute(text("""
        INSERT INTO debates (loksabha, session, dbslno, sitting_id, section_no, source, type_source, raw_html,
                             mp_list_raw, title, debate_date, source_url, raw_html_sha256)
        VALUES (18, 99, NULL, :s, 1, 'uncorrected', 'heading', '<p>x</p>', '[]', 'PROVISIONAL', :d, 'https://x/1.pdf',
                repeat('b', 64))"""),
        {"s": sitting, "d": DAY})
    return sitting


def html_row(record):
    return {"loksabha": 18, "session": int(record["session"]), "dbslno": int(record["dbSlno"]),
            "raw_html": "<p>corrected</p>", "mp_list_raw": "[]", "title": record["debateTitle"],
            "debate_type": "OTHER", "debate_type_code": 1, "debate_date": DAY, "contents": None, "keywords": [],
            "member_names": [], "source_url": "https://x", "raw_html_sha256": "c" * 64, "extra": "{}"}


def day_rows(conn):
    return sorted(tuple(r) for r in conn.execute(text(
        "SELECT source, title FROM debates WHERE debate_date = :d"), {"d": DAY}))


def test_the_swap_writes_the_corrected_debates_and_replaces_the_sitting(conn):
    sitting = provisional_day(conn)
    line = corrected.swap(OneConnection(conn), 18, DAY, [rec(1), rec(2)], fetch=lambda t, r: (html_row(r), None))
    assert "swap done: 2 corrected debates written" in line
    assert day_rows(conn) == [("html", "DEBATE 1"), ("html", "DEBATE 2")]
    state = conn.execute(text("SELECT state, note FROM sittings WHERE id = :i"), {"i": sitting}).one()
    assert tuple(state) == ("replaced", "replaced by the corrected text")


def test_one_failed_download_changes_nothing(conn):
    provisional_day(conn)
    fetch = lambda t, r: (None, "LS18/99/2: timeout") if r["dbSlno"] == "2" else (html_row(r), None)
    line = corrected.swap(OneConnection(conn), 18, DAY, [rec(1), rec(2)], fetch=fetch)
    assert "ERROR, 1 of 2 downloads failed, nothing changed" in line
    assert day_rows(conn) == [("uncorrected", "PROVISIONAL")]


def test_a_debate_of_another_date_changes_nothing(conn):
    provisional_day(conn)
    fetch = lambda t, r: ({**html_row(r), "debate_date": date(2099, 3, 2)}, None)
    line = corrected.swap(OneConnection(conn), 18, DAY, [rec(1)], fetch=fetch)
    assert "have another date, nothing changed" in line
    assert day_rows(conn) == [("uncorrected", "PROVISIONAL")]


def test_a_dry_run_downloads_nothing_and_changes_nothing(conn):
    provisional_day(conn)
    line = corrected.swap(OneConnection(conn), 18, DAY, [rec(1)], dry_run=True,
                          fetch=lambda t, r: pytest.fail("a dry run must not download"))
    assert "would write 1 corrected debates" in line and "1 provisional debates" in line
    assert day_rows(conn) == [("uncorrected", "PROVISIONAL")]


def test_the_import_writes_the_held_records_of_a_provisional_date(monkeypatch, tmp_path):
    from torko.ingest import import_debates
    monkeypatch.setattr(corrected, "HELD_FILE", tmp_path / "held.json")
    refs = [{"session": "8", "dbSlno": "1", "debateDate": "30/11/2026"},
            {"session": "8", "dbSlno": "2", "debateDate": "12/08/2026"}]
    monkeypatch.setattr(import_debates, "enumerate_refs", lambda ls: list(refs))
    import_debates.import_term(None, 18, 1, 10, {(18, 8, 2)}, None, False, {date(2026, 11, 30)})
    held = corrected.read_held()
    assert list(held) == ["2026-11-30"]
    assert held["2026-11-30"]["records"] == [refs[0]]


def test_a_dry_run_of_the_import_keeps_the_held_file(monkeypatch, tmp_path):
    from torko.ingest import import_debates
    monkeypatch.setattr(corrected, "HELD_FILE", tmp_path / "held.json")
    monkeypatch.setattr(import_debates, "enumerate_refs", lambda ls: [rec(1, "30/11/2026", 8)])
    import_debates.import_term(None, 18, 1, 10, set(), None, True, {date(2026, 11, 30)})
    assert not (tmp_path / "held.json").exists()

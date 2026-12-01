"""The provisional debates of the uncorrected PDF (db/init/24-provisional-sittings.sql) and the guard of the HTML import.

The database tests run inside one transaction and roll it back, so they leave no row. They are skipped when no
database answers, or when the database does not have the table app.sittings yet.
"""
from datetime import date

import pytest
from sqlalchemy import text

from torko.ingest import import_debates


@pytest.fixture
def conn():
    from torko.db.engine import get_engine
    try:
        c = get_engine().connect()
    except Exception as exc:  # no database on this machine
        pytest.skip(f"no database: {exc!s:.80}")
    trans = c.begin()
    if not c.execute(text("SELECT to_regclass('app.sittings')")).scalar():
        trans.rollback()
        c.close()
        pytest.skip("the database does not have app.sittings: run db/init/24-provisional-sittings.sql")
    yield c
    trans.rollback()
    c.close()


def add_sitting(conn, state="awaiting_review", day="2099-01-02", version=1) -> int:
    return conn.execute(text("""
        INSERT INTO sittings (term, session, sitting_date, version, files, fingerprint, full_day, state)
        VALUES (18, 99, :d, :v, '[]', repeat('a', 64), true, :st) RETURNING id"""),
        {"d": day, "v": version, "st": state}).scalar()


def add_provisional_debate(conn, sitting: int, section: int = 1, day="2099-01-02") -> int:
    return conn.execute(text("""
        INSERT INTO debates (loksabha, session, dbslno, sitting_id, section_no, source, type_source, raw_html,
                             mp_list_raw, title, debate_date, source_url, raw_html_sha256)
        VALUES (18, 99, NULL, :s, :n, 'uncorrected', 'heading', '<p>x</p>', '[]', 'A heading', :d, 'pdf',
                repeat('0', 64)) RETURNING id"""), {"s": sitting, "n": section, "d": day}).scalar()


def add_html_debate(conn, dbslno: int) -> int:
    return conn.execute(text("""
        INSERT INTO debates (loksabha, session, dbslno, raw_html, mp_list_raw, source_url, raw_html_sha256)
        VALUES (18, 99, :n, '', '[]', 'html', repeat('0', 64)) RETURNING id"""), {"n": dbslno}).scalar()


def add_speech(conn, debate: int) -> int:
    speech = conn.execute(text("""
        INSERT INTO speeches (debate_id, seq_start, seq_end, turn_count, interruption_count, word_count, char_count)
        VALUES (:d, 0, 0, 1, 0, 1, 1) RETURNING id"""), {"d": debate}).scalar()
    conn.execute(text("""
        INSERT INTO turns (debate_id, seq, speaker_label, text, word_count, char_count, speech_id)
        VALUES (:d, 0, 'SHRI X', 'x', 1, 1, :s)"""), {"d": debate, "s": speech})
    return speech


def test_a_provisional_debate_with_no_dbslno_lives_next_to_html_debates(conn):
    sitting = add_sitting(conn)
    add_html_debate(conn, -11)
    add_provisional_debate(conn, sitting, 1)
    add_provisional_debate(conn, sitting, 2)
    assert conn.execute(text("SELECT count(*) FROM debates WHERE session = 99")).scalar() == 3


def test_two_html_debates_with_the_same_key_cannot_exist(conn):
    add_html_debate(conn, -12)
    nested = conn.begin_nested()
    with pytest.raises(Exception, match="debates_natural_key"):
        add_html_debate(conn, -12)
    nested.rollback()


def test_two_sections_of_one_sitting_need_two_numbers(conn):
    sitting = add_sitting(conn)
    add_provisional_debate(conn, sitting, 1)
    nested = conn.begin_nested()
    with pytest.raises(Exception, match="debates_sitting_section"):
        add_provisional_debate(conn, sitting, 1)
    nested.rollback()


def test_a_provisional_debate_needs_its_sitting_and_an_html_debate_needs_its_dbslno(conn):
    nested = conn.begin_nested()
    with pytest.raises(Exception, match="debates_source_shape"):
        conn.execute(text("""
            INSERT INTO debates (loksabha, session, dbslno, source, raw_html, mp_list_raw, source_url, raw_html_sha256)
            VALUES (18, 99, NULL, 'html', '', '[]', 'x', repeat('0', 64))"""))
    nested.rollback()


def visible_to_site(conn, debate: int, speech: int) -> tuple[int, int, int]:
    """The rows of the debate, its speech, and its turn that the site user sees."""
    conn.execute(text("SET LOCAL ROLE torko_web"))
    try:
        return (conn.execute(text("SELECT count(*) FROM app.debates WHERE id = :d"), {"d": debate}).scalar(),
                conn.execute(text("SELECT count(*) FROM app.speeches WHERE id = :s"), {"s": speech}).scalar(),
                conn.execute(text("SELECT count(*) FROM app.turns WHERE debate_id = :d"), {"d": debate}).scalar())
    finally:
        conn.execute(text("RESET ROLE"))


def test_the_site_does_not_see_a_sitting_that_waits_for_review(conn):
    sitting = add_sitting(conn, "awaiting_review")
    debate = add_provisional_debate(conn, sitting)
    speech = add_speech(conn, debate)
    assert visible_to_site(conn, debate, speech) == (0, 0, 0)
    # The scripts, which log in as the owner, see every row.
    assert conn.execute(text("SELECT count(*) FROM debates WHERE id = :d"), {"d": debate}).scalar() == 1


def test_the_site_sees_a_published_sitting_and_every_html_debate(conn):
    sitting = add_sitting(conn, "processing")
    debate = add_provisional_debate(conn, sitting)
    speech = add_speech(conn, debate)
    conn.execute(text("UPDATE sittings SET state = 'published' WHERE id = :s"), {"s": sitting})
    assert visible_to_site(conn, debate, speech) == (1, 1, 1)
    html = add_html_debate(conn, -13)
    assert visible_to_site(conn, html, add_speech(conn, html)) == (1, 1, 1)


def test_the_guard_holds_the_search_records_of_a_provisional_date():
    refs = [{"debateDate": "30/11/2026", "dbSlno": 1}, {"debateDate": "12/08/2026", "dbSlno": 2}, {"dbSlno": 3}]
    held = import_debates.held_by_guard(refs, {date(2026, 11, 30)})
    assert held == [refs[0]]


def test_the_import_never_fetches_a_debate_of_a_provisional_date(monkeypatch):
    refs = [{"session": "8", "dbSlno": "1", "debateDate": "30/11/2026"},
            {"session": "8", "dbSlno": "2", "debateDate": "12/08/2026"}]
    fetched = []
    monkeypatch.setattr(import_debates, "enumerate_refs", lambda ls: list(refs))
    monkeypatch.setattr(import_debates, "fetch_one", lambda ls, r: fetched.append(r["dbSlno"]) or (None, None))
    import_debates.import_term(None, 18, 1, 10, set(), None, True, {date(2026, 11, 30)})
    assert fetched == ["2"]

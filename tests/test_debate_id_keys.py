"""The bill and stance tables find their debate by debate_id (db/init/23-debate-id.sql).

Each test runs inside one transaction and rolls it back, so it leaves no row.
The tests are skipped when no database answers or when the database does not have the new columns yet.
"""
import pytest
from sqlalchemy import text


@pytest.fixture
def conn():
    from torko.db.engine import get_engine
    try:
        c = get_engine().connect()
    except Exception as exc:  # no database on this machine
        pytest.skip(f"no database: {exc!s:.80}")
    trans = c.begin()
    has = c.execute(text("SELECT 1 FROM information_schema.columns "
                         "WHERE table_name = 'debate_bills' AND column_name = 'debate_id'")).scalar()
    if not has:
        trans.rollback()
        c.close()
        pytest.skip("the database does not have debate_bills.debate_id: run db/init/23-debate-id.sql")
    yield c
    trans.rollback()
    c.close()


def make_debate_with_bill(conn) -> dict:
    """One debate, one speech, one extraction, one bill link, and one stance. Returns the ids."""
    debate = conn.execute(text("""
        INSERT INTO debates (loksabha, session, dbslno, raw_html, mp_list_raw, source_url, raw_html_sha256)
        VALUES (18, 99, -1, '', '[]', 'test', repeat('0', 64)) RETURNING id""")).scalar()
    speech = conn.execute(text("""
        INSERT INTO speeches (debate_id, seq_start, seq_end, turn_count, interruption_count, word_count, char_count)
        VALUES (:d, 1, 1, 1, 0, 10, 50) RETURNING id"""), {"d": debate}).scalar()
    bill = conn.execute(text("""
        INSERT INTO bills (name, year, loksabha, bill_key) VALUES ('Test Bill', 2026, 18, 'test-bill-2026-ls18')
        RETURNING id""")).scalar()
    model = conn.execute(text("SELECT id FROM models ORDER BY id LIMIT 1")).scalar()
    extraction = conn.execute(text("""
        INSERT INTO bill_extractions (debate_id, model_id, prompt_version, input_sha256, raw)
        VALUES (:d, :m, 'v0', repeat('0', 64), '{}') RETURNING id"""), {"d": debate, "m": model}).scalar()
    conn.execute(text("""
        INSERT INTO debate_bills (extraction_id, debate_id, position, bill_id, printed, quote, name_found, kept)
        VALUES (:e, :d, 1, :b, 'Test Bill', 'Test Bill', true, true)"""), {"e": extraction, "d": debate, "b": bill})
    conn.execute(text("""
        INSERT INTO speech_stances (speech_id, bill_id, question_version, model, state_source, stance_p, stance,
                                    reasons_p, on_bill_p)
        VALUES (:s, :b, 'v0', 'test', 'speech', '{1,0,0,0}', 'for', '{0}', '{0}')"""), {"s": speech, "b": bill})
    return {"debate": debate, "speech": speech, "bill": bill, "extraction": extraction}


def count(conn, sql: str, **params) -> int:
    return conn.execute(text(sql), params).scalar()


def test_the_delete_of_a_debate_deletes_its_extraction_bill_links_and_stances(conn):
    ids = make_debate_with_bill(conn)
    # A speech does not go with its debate by itself. The delete of the speech takes its stance.
    conn.execute(text("DELETE FROM speeches WHERE debate_id = :d"), {"d": ids["debate"]})
    conn.execute(text("DELETE FROM debates WHERE id = :d"), {"d": ids["debate"]})
    assert count(conn, "SELECT count(*) FROM bill_extractions WHERE id = :e", e=ids["extraction"]) == 0
    assert count(conn, "SELECT count(*) FROM debate_bills WHERE debate_id = :d", d=ids["debate"]) == 0
    assert count(conn, "SELECT count(*) FROM speech_stances WHERE speech_id = :s", s=ids["speech"]) == 0


def test_a_bill_row_stays_when_its_last_debate_goes(conn):
    ids = make_debate_with_bill(conn)
    conn.execute(text("DELETE FROM speeches WHERE debate_id = :d"), {"d": ids["debate"]})
    conn.execute(text("DELETE FROM debates WHERE id = :d"), {"d": ids["debate"]})
    assert count(conn, "SELECT count(*) FROM bills WHERE id = :b", b=ids["bill"]) == 1


def test_a_speech_with_a_summary_still_stops_the_delete_of_its_debate(conn):
    """The guard of a new parse: a speech with paid answers is never deleted by a cascade."""
    ids = make_debate_with_bill(conn)
    nested = conn.begin_nested()
    with pytest.raises(Exception, match="foreign key"):
        conn.execute(text("DELETE FROM debates WHERE id = :d"), {"d": ids["debate"]})
    nested.rollback()


def test_one_bill_links_to_two_debates_by_their_ids(conn):
    """The key of a bill link is (debate_id, position). It does not read the dbslno."""
    first = make_debate_with_bill(conn)
    other = conn.execute(text("""
        INSERT INTO debates (loksabha, session, dbslno, raw_html, mp_list_raw, source_url, raw_html_sha256)
        VALUES (18, 99, -2, '', '[]', 'test', repeat('0', 64)) RETURNING id""")).scalar()
    model = conn.execute(text("SELECT id FROM models ORDER BY id LIMIT 1")).scalar()
    extraction = conn.execute(text("""
        INSERT INTO bill_extractions (debate_id, model_id, prompt_version, input_sha256, raw)
        VALUES (:d, :m, 'v0', repeat('0', 64), '{}') RETURNING id"""), {"d": other, "m": model}).scalar()
    conn.execute(text("""
        INSERT INTO debate_bills (extraction_id, debate_id, position, bill_id, printed, quote, name_found, kept)
        VALUES (:e, :d, 1, :b, 'Test Bill', 'Test Bill', true, true)"""),
        {"e": extraction, "d": other, "b": first["bill"]})
    assert count(conn, "SELECT count(*) FROM debate_bills WHERE bill_id = :b", b=first["bill"]) == 2


def test_the_bill_input_finds_a_debate_by_its_id(conn):
    from torko.enrich.bills import bill_extract as be
    ids = make_debate_with_bill(conn)
    found = be.build_input(conn, ids["debate"])
    assert found["debate_id"] == ids["debate"]
    assert be.debate_name(found) == "LS18-99--1"
    assert be.debate_name({**found, "dbslno": None}) == f"LS18-99-id{ids['debate']}"

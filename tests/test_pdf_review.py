"""The manual review of a provisional sitting (src/torko/ingest/pdf/review.py) and the name decisions in the parse.

The database tests run inside one transaction and roll it back, so they leave no row.
"""
from datetime import date

import pytest
from sqlalchemy import text

from torko.identity.label_attribution import normalize_label
from torko.ingest import populate_turns
from torko.ingest.pdf import promote, review

DAY = date(2099, 4, 1)
LABEL = "श्री परीक्षा नाम (परीक्षा)"


@pytest.fixture
def conn():
    from torko.db.engine import get_engine
    try:
        c = get_engine().connect()
    except Exception as exc:  # no database on this machine
        pytest.skip(f"no database: {exc!s:.80}")
    trans = c.begin()
    if not c.execute(text("SELECT to_regclass('pipeline.provisional_name_decisions')")).scalar():
        trans.rollback()
        c.close()
        pytest.skip("the database does not have the provisional tables: run db/init/24-provisional-sittings.sql")
    yield c
    trans.rollback()
    c.close()


def make_day(conn, day=DAY, state="awaiting_review", version=1) -> dict:
    """A sitting with one debate, one speech of LABEL with a summary and a stance, and one turn of the chair."""
    sitting = conn.execute(text("""
        INSERT INTO sittings (term, session, sitting_date, version, files, fingerprint, full_day, state)
        VALUES (18, 99, :d, :v, '[]', repeat('b', 64), true, :st) RETURNING id"""),
        {"d": day, "v": version, "st": state}).scalar()
    debate = conn.execute(text("""
        INSERT INTO debates (loksabha, session, sitting_id, section_no, source, type_source, raw_html, mp_list_raw,
                             title, debate_date, source_url, raw_html_sha256)
        VALUES (18, 99, :s, 1, 'uncorrected', 'heading', '', '[]', 'T', :d, 'pdf', repeat('0', 64)) RETURNING id"""),
        {"s": sitting, "d": day}).scalar()
    speech = conn.execute(text("""
        INSERT INTO speeches (debate_id, seq_start, seq_end, turn_count, interruption_count, word_count, char_count)
        VALUES (:d, 0, 0, 1, 0, 100, 500) RETURNING id"""), {"d": debate}).scalar()
    conn.execute(text("""INSERT INTO turns (debate_id, seq, speaker_label, text, word_count, char_count, speech_id)
                         VALUES (:d, 0, :l, 'words', 100, 500, :s)"""), {"d": debate, "l": LABEL, "s": speech})
    model = conn.execute(text("SELECT id FROM models ORDER BY id LIMIT 1")).scalar()
    conn.execute(text("INSERT INTO speech_extractions (speech_id, prompt_version, summary, model_id) "
                      "VALUES (:s, 'v0', 'A summary.', :m)"), {"s": speech, "m": model})
    conn.execute(text("INSERT INTO bills (name, year, loksabha, bill_key) VALUES ('R Bill', 2099, 18, "
                      "'r-bill-2099-ls18') ON CONFLICT (bill_key) DO NOTHING"))
    bill = conn.execute(text("SELECT id FROM bills WHERE bill_key = 'r-bill-2099-ls18'")).scalar()
    conn.execute(text("""
        INSERT INTO speech_stances (speech_id, bill_id, question_version, model, state_source, stance_p, stance,
                                    reasons_p, on_bill_p)
        VALUES (:s, :b, 'v0', 't', 'speech', '{0,1,0,0}', 'against', '{0}', '{0}')"""), {"s": speech, "b": bill})
    return {"sitting": sitting, "debate": debate, "speech": speech}


def a_person(conn) -> int:
    return conn.execute(text("SELECT id FROM persons ORDER BY id LIMIT 1")).scalar()


def test_a_name_fix_keeps_the_speech_id_the_summary_and_the_stance(conn):
    ids = make_day(conn)
    person = a_person(conn)
    key = review.record_decision(conn, 18, DAY, LABEL, person, "test")
    assert review.apply_decision(conn, DAY, key, person) == (1, 1)
    row = conn.execute(text("""
        SELECT s.id, s.person_id, x.summary, st.stance FROM speeches s
        JOIN speech_extractions x ON x.speech_id = s.id JOIN speech_stances st ON st.speech_id = s.id
        WHERE s.id = :s"""), {"s": ids["speech"]}).one()
    assert tuple(row) == (ids["speech"], person, "A summary.", "against")
    assert conn.execute(text("SELECT name_source FROM turns WHERE speech_id = :s"), {"s": ids["speech"]}).scalar() == "review"


def test_a_fix_to_no_person_and_a_second_fix_of_the_same_label(conn):
    ids = make_day(conn)
    review.record_decision(conn, 18, DAY, LABEL, a_person(conn), None)
    key = review.record_decision(conn, 18, DAY, LABEL, None, "no person")
    review.apply_decision(conn, DAY, key, None)
    assert conn.execute(text("SELECT person_id FROM speeches WHERE id = :s"), {"s": ids["speech"]}).scalar() is None
    rows = conn.execute(text("SELECT person_id, note FROM provisional_name_decisions WHERE sitting_date = :d"),
                        {"d": DAY}).all()
    assert [tuple(r) for r in rows] == [(None, "no person")]


def test_a_fix_changes_only_its_own_day(conn):
    other_day = date(2099, 4, 2)
    other = make_day(conn, day=other_day)
    key = review.record_decision(conn, 18, DAY, LABEL, a_person(conn), None)
    make_day_ids = make_day(conn)
    review.apply_decision(conn, DAY, key, a_person(conn))
    assert conn.execute(text("SELECT person_id FROM speeches WHERE id = :s"), {"s": other["speech"]}).scalar() is None
    assert conn.execute(text("SELECT person_id FROM speeches WHERE id = :s"),
                        {"s": make_day_ids["speech"]}).scalar() == a_person(conn)


def test_the_decision_key_is_the_normalised_label(conn):
    key = review.record_decision(conn, 18, DAY, "  " + LABEL + "  ", None, None)
    assert key == normalize_label(LABEL)


def test_the_parse_reads_the_decisions_by_term_day_and_label(conn, monkeypatch):
    person = a_person(conn)
    review.record_decision(conn, 18, DAY, LABEL, person, None)

    class Engine:
        def connect(self):
            class Ctx:
                def __enter__(_):
                    return conn

                def __exit__(_, *a):
                    return False
            return Ctx()
    found = populate_turns.provisional_decision_lookup(Engine())
    assert found[(18, DAY, normalize_label(LABEL))] == person


def test_a_database_error_stops_the_parse_and_loses_no_correction():
    class Engine:
        def connect(self):
            raise ConnectionError("the database is down")
    with pytest.raises(ConnectionError):
        populate_turns.provisional_decision_lookup(Engine())


def test_approve_publishes_and_retires_the_older_version(conn):
    old = make_day(conn, state="published", version=1)
    new = make_day(conn, state="awaiting_review", version=2)
    assert review.newest_live(conn, DAY)["id"] == new["sitting"]
    promote.publish(conn, new["sitting"])
    states = dict(conn.execute(text("SELECT version, state FROM sittings WHERE sitting_date = :d"), {"d": DAY}).all())
    assert states == {1: "replaced", 2: "published"}
    assert conn.execute(text("SELECT count(*) FROM debates WHERE sitting_id = :s"), {"s": old["sitting"]}).scalar() == 0


def test_the_report_lists_the_speech_the_label_and_the_stance(conn):
    make_day(conn)
    text_ = review.report(conn, review.newest_live(conn, DAY))
    assert LABEL in text_ and "**no member**" in text_
    assert "R Bill (2099): against" in text_


def test_alias_adds_a_label_once_and_stops_on_a_label_of_another_person(conn):
    persons = list(conn.execute(text("SELECT id FROM persons ORDER BY id LIMIT 2")).scalars())
    key = normalize_label("SHRI TEST ALIAS LABEL (NOWHERE)")
    assert review.add_alias(conn, 18, key, persons[0], DAY) == 1
    assert review.add_alias(conn, 18, key, persons[0], DAY) == 0
    with pytest.raises(SystemExit, match="already name another person"):
        review.add_alias(conn, 18, key, persons[1], DAY)

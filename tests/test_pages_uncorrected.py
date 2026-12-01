"""The pages of a provisional debate of the uncorrected PDF: the API field source and the noindex check.

The database tests run inside one transaction and roll it back, so they leave no row.
"""
import pytest
from sqlalchemy import text

from torko.web import site_head
from torko.web.pages import common, debate, speech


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


def provisional(conn) -> tuple[int, int]:
    sitting = conn.execute(text("""
        INSERT INTO sittings (term, session, sitting_date, version, files, fingerprint, full_day, state)
        VALUES (18, 8, '2099-05-01', 1, '[]', repeat('c', 64), true, 'published') RETURNING id""")).scalar()
    debate_id = conn.execute(text("""
        INSERT INTO debates (loksabha, session, sitting_id, section_no, source, type_source, raw_html, mp_list_raw,
                             title, debate_type, debate_date, source_url, raw_html_sha256)
        VALUES (18, 8, :s, 1, 'uncorrected', 'heading', '', '[]', 'SOME BILL', 'GOVERNMENT BILLS', '2099-05-01',
                'https://sansad.in/getFile/x#page=4', repeat('0', 64)) RETURNING id"""), {"s": sitting}).scalar()
    speech_id = conn.execute(text("""
        INSERT INTO speeches (debate_id, seq_start, seq_end, turn_count, interruption_count, word_count, char_count)
        VALUES (:d, 0, 0, 1, 0, 120, 600) RETURNING id"""), {"d": debate_id}).scalar()
    conn.execute(text("INSERT INTO turns (debate_id, seq, speaker_label, text, word_count, char_count, speech_id) "
                      "VALUES (:d, 0, 'SHRI X', 'Some words.', 120, 600, :s)"), {"d": debate_id, "s": speech_id})
    return debate_id, speech_id


def test_the_debate_and_the_speech_send_the_source_and_the_pdf_link(conn):
    debate_id, speech_id = provisional(conn)
    page = debate.debate_page(conn, debate_id)
    assert (page["source"], page["source_url"]) == ("uncorrected", "https://sansad.in/getFile/x#page=4")
    assert page["kind"] == "bill"
    assert speech.speech_page(conn, speech_id)["source"] == "uncorrected"
    assert common.speech_rows(conn, [speech_id], with_tags=False)[0]["source"] == "uncorrected"


def test_the_head_of_a_provisional_page_has_noindex(conn):
    debate_id, speech_id = provisional(conn)
    assert site_head.debate_is_provisional(conn, debate_id)
    assert site_head.speech_head(conn, speech_id)["noindex"] is True
    html_debate = conn.execute(text("SELECT id FROM debates WHERE source = 'html' LIMIT 1")).scalar()
    if html_debate:
        assert not site_head.debate_is_provisional(conn, html_debate)
    assert not site_head.debate_is_provisional(conn, -1)

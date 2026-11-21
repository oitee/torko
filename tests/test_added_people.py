"""The added people and the Rajya Sabha links come from three tables (scripts/load_added_people.py).

The first test needs no database. The other tests read the local database, and they are skipped when no database
answers.
"""
import sys
from pathlib import Path

import pytest
from sqlalchemy import text

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from load_added_people import check_not_empty  # noqa: E402


def test_the_load_stops_when_a_table_is_empty():
    with pytest.raises(SystemExit, match="links"):
        check_not_empty({"people": [{}], "links": [], "seats": [{}]})
    with pytest.raises(SystemExit, match="people, links, seats"):
        check_not_empty({})
    check_not_empty({"people": [{}], "links": [{}], "seats": [{}]})


@pytest.fixture(scope="module")
def conn():
    from db import get_engine
    try:
        c = get_engine().connect()
    except Exception as exc:  # no database on this machine
        pytest.skip(f"no database: {exc!s:.80}")
    with c:
        yield c


def test_each_added_person_is_one_person(conn):
    missing = conn.execute(text("""
        SELECT a.name FROM pipeline.added_people a
        WHERE NOT EXISTS (SELECT 1 FROM app.persons p WHERE p.name = a.name AND p.sansad_id IS NULL
                          AND p.rajya_sabha_id IS NOT DISTINCT FROM a.rajya_sabha_id)""")).scalars().all()
    assert missing == []


def test_each_link_is_on_its_person(conn):
    wrong = conn.execute(text("""
        SELECT l.rajya_sabha_id FROM pipeline.rajya_sabha_links l JOIN app.persons p ON p.id = l.person_id
        WHERE p.rajya_sabha_id IS DISTINCT FROM l.rajya_sabha_id OR p.sansad_id IS NULL""")).scalars().all()
    assert wrong == []


def test_each_seat_names_an_added_person_with_a_term_row(conn):
    missing = conn.execute(text("""
        SELECT s.name, s.term FROM pipeline.added_people_seats s
        WHERE NOT EXISTS (SELECT 1 FROM app.speakers k JOIN app.persons p ON p.id = k.person_id
                          WHERE p.name = s.name AND k.lok_sabha_term = s.term AND k.source = 'added-person'
                          AND k.constituency = s.seat)""")).all()
    assert missing == []

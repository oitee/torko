"""Each row of the five tables of facts about members must say where its fact came from (db/init/21-party-sources.sql).

These tests read the local database, and they are skipped when no database answers. Each test tries to add a row
with no source inside a transaction, expects the database to refuse it, and then rolls the transaction back.
"""
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError


@pytest.fixture()
def conn():
    from torko.db.engine import get_engine
    try:
        c = get_engine().connect()
    except Exception as exc:  # no database on this machine
        pytest.skip(f"no database: {exc!s:.80}")
    with c:
        yield c


ROWS_WITH_NO_SOURCE = {
    "party_manual": "INSERT INTO pipeline.party_manual (term, mpsno, name, party) VALUES (13, 1, 'X', 'INC')",
    "party_manual, not a link": "INSERT INTO pipeline.party_manual (term, mpsno, name, party, source_url) "
                                "VALUES (13, 1, 'X', 'INC', 'a book')",
    "party_events": "INSERT INTO pipeline.party_events (term, mpsno, name, party, kind) VALUES (13, 1, 'X', 'INC', 'election')",
    "party_changes": "INSERT INTO pipeline.party_changes (term, mpsno, name) VALUES (13, 1, 'X')",
    "non_member_parties": "INSERT INTO pipeline.non_member_parties (term, mpsno, name, party) VALUES (13, 1, 'X', 'INC')",
    "manual_states, a state": "INSERT INTO pipeline.manual_states (term, mpsno, name, state, note) "
                              "VALUES (13, 1, 'X', 'Bihar', 'a note is not enough for a state')",
    "manual_states, no state": "INSERT INTO pipeline.manual_states (term, mpsno, name) VALUES (13, 1, 'X')",
}


@pytest.mark.parametrize("sql", ROWS_WITH_NO_SOURCE.values(), ids=ROWS_WITH_NO_SOURCE.keys())
def test_a_fact_with_no_source_is_refused(conn, sql):
    with conn.begin() as tx:
        with pytest.raises(IntegrityError):
            conn.execute(text(sql))
        tx.rollback()


def test_a_state_with_a_source_link_is_accepted(conn):
    with conn.begin() as tx:
        conn.execute(text("INSERT INTO pipeline.manual_states (term, mpsno, name, state, source_url) "
                          "VALUES (13, 1, 'X', 'Bihar', 'https://example.org/x')"))
        tx.rollback()

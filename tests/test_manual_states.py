"""The hand-made states and the state names come from tables of the schema pipeline.

The tests with the fixture tables or spellings read the local database, and they are skipped when no database
answers. The other tests need no database.
"""
import csv

import pytest

from torko.identity import party_history as ph
from torko.identity.load_party_history import read_manual_states, read_state_names


@pytest.fixture(scope="module")
def tables():
    from torko.db.engine import get_engine
    try:
        conn = get_engine().connect()
    except Exception as exc:  # no database on this machine
        pytest.skip(f"no database: {exc!s:.80}")
    with conn:
        return {t: ph.read_source(conn, t) for t in ("manual_states", "state_names")}


@pytest.fixture(scope="module")
def spellings(tables):
    return read_state_names(tables["state_names"])


def test_only_filled_rows_are_returned():
    rows = [{"term": 13, "mpsno": 524, "name": "A", "state": " Uttar Pradesh "},
            {"term": 13, "mpsno": 552, "name": "B", "state": ""}]
    assert read_manual_states(rows) == [{"term": 13, "mpsno": 524, "state": "Uttar Pradesh"}]


def test_two_rows_for_one_member_and_term_stop_the_load():
    rows = [{"term": 13, "mpsno": 524, "name": "A", "state": ""},
            {"term": 13, "mpsno": 524, "name": "A", "state": "Bihar"}]
    with pytest.raises(SystemExit):
        read_manual_states(rows)


def test_two_rows_for_one_spelling_stop_the_load():
    with pytest.raises(SystemExit):
        read_state_names([{"spelling": "Orissa", "state": "Odisha"}, {"spelling": "Orissa ", "state": "Odisha"}])


def test_the_table_reads(tables):
    assert read_manual_states(tables["manual_states"])


def test_every_source_spelling_has_a_fixed_name(spellings):
    import glob
    import json

    from torko.identity.load_party_history import TSV

    with open(TSV, encoding="utf-8", newline="") as f:
        used = {r["state"] for r in csv.DictReader(f, delimiter="\t") if r["state"]}
    for path in glob.glob(str(TSV.parent.parent / "raw" / "sansad_ls*.json")):
        with open(path, encoding="utf-8") as f:
            used |= {(m.get("stateName") or "").strip() for m in json.load(f)} - {""}
    assert used - set(spellings) == set()


def test_each_fixed_name_maps_to_itself(spellings):
    assert all(spellings.get(n) == n for n in set(spellings.values()) if n)
    assert spellings["Orissa"] == "Odisha" and spellings["NCT of Delhi"] == "Delhi"
    assert spellings["Nominated"] == ""


def test_state_tag_ids_reads_tag_names_through_the_map_and_drops_ties():
    from torko.identity.load_party_history import state_tag_ids

    spellings = {"Pondicherry": "Puducherry", "Puducherry": "Puducherry", "Delhi": "Delhi", "Goa": "Goa"}
    tags = [(1, "Pondicherry"), (2, "Delhi"), (3, "Delhi"), (4, "Goa")]
    assert state_tag_ids(["Puducherry", "Delhi", "Goa"], tags, spellings) == {"Puducherry": 1, "Goa": 4}


def test_state_id_of():
    from torko.identity.load_party_history import state_id_of

    spellings, ids = {"Orissa": "Odisha", "Odisha": "Odisha", "Nominated": ""}, {"Odisha": 7}
    assert state_id_of("Orissa ", spellings, ids, "x") == 7
    assert state_id_of("", spellings, ids, "x") is None
    assert state_id_of("Nominated", spellings, ids, "x") is None
    with pytest.raises(SystemExit):
        state_id_of("Oddisha", spellings, ids, "x")

"""The party events, the party codes, and the non-member parties come from tables of the schema pipeline.

These tests read the local database, and they are skipped when no database answers.
"""
import csv
import json
import re
from datetime import date
from pathlib import Path

import pytest

from torko.identity import party_history as ph

DATA = Path(__file__).resolve().parent.parent / "data" / "party_history"

# The first day of each term and the last sitting in the debates.
TERMS = {13: (date(1999, 10, 20), date(2004, 2, 5)), 14: (date(2004, 6, 2), date(2009, 2, 26)),
         15: (date(2009, 6, 1), date(2014, 2, 21)), 16: (date(2014, 6, 4), date(2019, 2, 13)),
         17: (date(2019, 6, 17), date(2024, 2, 10)), 18: (date(2024, 6, 24), None)}
KINDS = {"election", "by-election", "split", "merger", "expulsion"}


@pytest.fixture(scope="module")
def tables():
    from torko.db.engine import get_engine
    try:
        conn = get_engine().connect()
    except Exception as exc:  # no database on this machine
        pytest.skip(f"no database: {exc!s:.80}")
    with conn:
        return {t: ph.read_source(conn, t) for t in ("party_events", "party_codes", "non_member_parties")}


@pytest.fixture(scope="module")
def events(tables):
    return tables["party_events"]


@pytest.fixture(scope="module")
def known(tables):
    codes = set()
    for term in TERMS:
        for m in json.loads((DATA / "raw" / f"sansad_ls{term}.json").read_text(encoding="utf-8")):
            codes.add((m.get("partySname") or "").strip())
    codes |= {r["code"].strip() for r in tables["party_codes"]}
    return codes - {"", "Not Available"}


def _members(term):
    return {m["mpsno"] for m in json.loads((DATA / "raw" / f"sansad_ls{term}.json").read_text(encoding="utf-8"))}


def test_events_table_is_not_empty_and_kinds_are_known(events):
    assert len(events) > 0
    assert {e["kind"] for e in events} <= KINDS


def test_each_party_code_is_known(events, known):
    assert {e["party"] for e in events} <= known


def test_each_member_sat_in_the_term_of_the_event(events):
    for e in events:
        assert int(e["mpsno"]) in _members(int(e["term"])), e


def test_an_election_row_has_no_date_and_a_dated_row_falls_inside_its_term(events):
    for e in events:
        if e["kind"] == "election":
            assert e["effective_from"] == "", e
            continue
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", e["effective_from"]), e
        start, last = TERMS[int(e["term"])]
        d = date.fromisoformat(e["effective_from"])
        assert start < d and (last is None or d <= last), e


def test_no_two_rows_for_one_member_on_one_date(events):
    keys = [(e["term"], e["mpsno"], e["kind"] == "election", e["effective_from"]) for e in events]
    assert len(keys) == len(set(keys))


def _rows(path):
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f, delimiter="\t"))


def test_a_reassignment_moves_turns_away_from_a_member_who_did_not_sit_in_the_term():
    # Example: Arjun Singh of West Bengal (5038) first sat in term 17, so his term 14 turns
    # belong to the Congress minister Arjun Singh (2973).
    rows = _rows(DATA.parent / "turn_reassignments.tsv")
    assert rows
    for r in rows:
        assert int(r["from_mpsno"]) not in _members(int(r["term"])), r
        assert r["from_mpsno"] != r["to_mpsno"]


def test_a_non_member_party_is_for_a_speaker_without_a_seat_in_that_term(tables, known):
    rows = tables["non_member_parties"]
    assert rows
    for r in rows:
        assert int(r["mpsno"]) not in _members(int(r["term"])), r
        assert r["party"] in known, r

"""Tests of the member list check in load_roster. No network."""

import pytest

from torko.identity.load_roster import members_of


def payload(count, total):
    return {"membersDtoList": [{"mpsno": i} for i in range(count)], "metaDatasDto": {"totalElements": total}}


def test_whole_list_passes():
    assert len(members_of(payload(5427, 5427))) == 5427


def test_cut_list_stops():
    # The case of a by-election: the source has one member more than the page holds.
    with pytest.raises(SystemExit, match="5427 of 5428"):
        members_of(payload(5427, 5428))


def test_list_with_no_total_stops():
    with pytest.raises(SystemExit, match="totalElements"):
        members_of({"membersDtoList": [{"mpsno": 1}]})


def test_empty_list_with_a_total_stops():
    with pytest.raises(SystemExit, match="0 of 12"):
        members_of({"membersDtoList": None, "metaDatasDto": {"totalElements": 12}})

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


class _Resp:
    def __init__(self, status, payload=None):
        self.status_code, self._payload = status, payload

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(f"{self.status_code} Server Error")

    def json(self):
        return self._payload


def test_member_list_tries_again_after_a_server_error(monkeypatch):
    from torko.identity import load_roster
    answers = [_Resp(500), _Resp(200, {"membersDtoList": [{"mpsno": 1}], "metaDatasDto": {"totalElements": 1}})]
    monkeypatch.setattr(load_roster.requests, "get", lambda *a, **k: answers.pop(0))
    waits = []
    assert load_roster.fetch_all_members(waits=(5,), sleep=waits.append) == [{"mpsno": 1}]
    assert waits == [5]


def test_member_list_down_keeps_the_stored_list(monkeypatch, capsys):
    from torko.identity import load_roster
    monkeypatch.setattr(load_roster.requests, "get", lambda *a, **k: _Resp(500))
    monkeypatch.setattr(load_roster, "RETRY_WAITS", ())
    monkeypatch.setattr(load_roster, "load", lambda members: pytest.fail("load must not run"))
    load_roster.main()
    assert "The stored member list stays" in capsys.readouterr().out


def test_cut_list_still_stops_the_job_after_a_good_answer(monkeypatch):
    from torko.identity import load_roster
    payload = {"membersDtoList": [{"mpsno": 1}], "metaDatasDto": {"totalElements": 2}}
    monkeypatch.setattr(load_roster.requests, "get", lambda *a, **k: _Resp(200, payload))
    with pytest.raises(SystemExit):
        load_roster.fetch_all_members(waits=())

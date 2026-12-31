import pytest

from torko.llm import client as llm
from torko.llm import usage


class _Resp:
    def __init__(self, status, data=None):
        self.status_code, self._data, self.text = status, data, ""

    def json(self):
        return self._data


def test_generate_sends_the_schema_and_reads_the_answer_without_thoughts(monkeypatch):
    sent = {}

    def post(url, json, headers, timeout):
        sent.update(json)
        return _Resp(200, {"candidates": [{"content": {"parts": [{"text": "x", "thought": True}, {"text": '{"a": 1}'}]}}],
                           "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 2}})

    monkeypatch.setattr(llm.requests, "post", post)
    answer, tokens = llm.generate("m", "system", "body", "key", {"type": "object"})
    assert answer == {"a": 1}
    assert tokens == {"input": 5, "output": 2, "thinking": None}
    assert sent["generationConfig"]["responseJsonSchema"] == {"type": "object"}


def test_generate_raises_on_a_client_error(monkeypatch):
    monkeypatch.setattr(llm.requests, "post", lambda *a, **k: _Resp(400))
    with pytest.raises(llm.ApiError):
        llm.generate("m", "s", "b", "k", {})


def test_generate_asks_again_after_a_dropped_connection(monkeypatch):
    calls = []

    def post(url, json, headers, timeout):
        calls.append(1)
        if len(calls) == 1:
            raise llm.requests.ConnectionError("Connection reset by peer")
        return _Resp(200, {"candidates": [{"content": {"parts": [{"text": '{"a": 1}'}]}}], "usageMetadata": {}})

    monkeypatch.setattr(llm.requests, "post", post)
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    answer, _ = llm.generate("m", "s", "b", "k", {})
    assert answer == {"a": 1}
    assert len(calls) == 2


def test_generate_stops_after_the_last_attempt_when_the_network_stays_down(monkeypatch):
    def post(*a, **k):
        raise llm.requests.Timeout("read timed out")

    monkeypatch.setattr(llm.requests, "post", post)
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    with pytest.raises(llm.ApiError):
        llm.generate("m", "s", "b", "k", {}, retries=3)


OK = {"candidates": [{"content": {"parts": [{"text": '{"a": 1}'}]}}],
      "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 2, "thoughtsTokenCount": 3}}


def _calls(monkeypatch, results):
    """Post gives each item of results in turn. Returns the (tier, timeout) of each call."""
    calls = []

    def post(url, json, headers, timeout):
        calls.append((json.get("serviceTier"), timeout))
        out = results[len(calls) - 1]
        if isinstance(out, Exception):
            raise out
        return out

    clock = [0.0]
    monkeypatch.setattr(llm.requests, "post", post)
    monkeypatch.setattr(llm, "_flex_down_since", {})
    monkeypatch.setattr(llm.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(llm.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    return calls


def test_a_call_asks_for_the_standard_price_by_default(monkeypatch):
    monkeypatch.delenv("TORKO_LLM_TIER", raising=False)
    calls = _calls(monkeypatch, [_Resp(200, OK)])
    llm.generate("m", "s", "b", "k", {})
    assert calls == [(None, 300)]


def test_a_flex_call_waits_longer_and_asks_again_when_there_is_no_capacity(monkeypatch):
    monkeypatch.setenv("TORKO_LLM_TIER", "flex")
    calls = _calls(monkeypatch, [_Resp(503), _Resp(429), _Resp(200, OK)])
    assert llm.generate("m", "s", "b", "k", {})[0] == {"a": 1}
    assert calls == [("flex", 900)] * 3


def test_a_step_waits_for_flex_one_time_then_pays_the_standard_price(monkeypatch):
    # Real case, 31 December 2026: flex refused 16 of 16 calls of the larger model with HTTP 503.
    monkeypatch.setenv("TORKO_LLM_TIER", "flex")
    refused = 34   # waits of 5, 10, 20 and 40 seconds, then 60 seconds each, until 30 minutes are over
    calls = _calls(monkeypatch, [_Resp(503)] * refused + [_Resp(200, OK)] * 3)
    llm.generate("m", "s", "b", "k", {})
    assert calls == [("flex", 900)] * refused + [(None, 300)]
    llm.generate("m", "s", "b", "k", {})
    assert calls[-1] == (None, 300) and len(calls) == refused + 2
    llm.generate("another model", "s", "b", "k", {})
    assert calls[-1] == ("flex", 900)


def test_a_flex_answer_starts_the_wait_again(monkeypatch):
    monkeypatch.setenv("TORKO_LLM_TIER", "flex")
    calls = _calls(monkeypatch, [_Resp(503)] * 20 + [_Resp(200, OK)] + [_Resp(503)] * 20 + [_Resp(200, OK)])
    llm.generate("m", "s", "b", "k", {})
    llm.generate("m", "s", "b", "k", {})
    assert calls == [("flex", 900)] * 42


def test_one_flex_timeout_is_enough_for_the_standard_price(monkeypatch):
    monkeypatch.setenv("TORKO_LLM_TIER", "flex")
    calls = _calls(monkeypatch, [llm.requests.Timeout("read timed out"), _Resp(200, OK)])
    llm.generate("m", "s", "b", "k", {})
    assert calls == [("flex", 900), (None, 300)]


def test_no_credit_stops_a_flex_call_at_once(monkeypatch):
    monkeypatch.setenv("TORKO_LLM_TIER", "flex")
    calls = _calls(monkeypatch, [_Resp(402)])
    with pytest.raises(llm.ApiError, match="402"):
        llm.generate("m", "s", "b", "k", {})
    assert len(calls) == 1


def test_an_unknown_tier_stops_before_the_call(monkeypatch):
    monkeypatch.setenv("TORKO_LLM_TIER", "cheap")
    calls = _calls(monkeypatch, [])
    with pytest.raises(SystemExit):
        llm.generate("m", "s", "b", "k", {})
    assert calls == []


def test_the_usage_file_sums_the_calls_of_each_tier(monkeypatch, tmp_path):
    monkeypatch.setenv("TORKO_LLM_USAGE_FILE", str(tmp_path / "run" / "usage.jsonl"))
    monkeypatch.setenv("TORKO_LLM_TIER", "flex")
    reported = {**OK, "usageMetadata": {**OK["usageMetadata"], "serviceTier": "FLEX"}}
    _calls(monkeypatch, [_Resp(200, reported), _Resp(200, reported), llm.requests.Timeout("slow"), _Resp(200, OK)])
    for _ in range(3):
        llm.generate("m", "s", "b", "k", {})
    rows = usage.totals()
    assert [(r["asked"], r["answered"], r["calls"], r["input"], r["output"], r["thinking"]) for r in rows] == [
        ("flex", "flex", 2, 10, 4, 6), ("standard", None, 1, 5, 2, 3)]
    assert "tier flex: 2 calls" in usage.lines(rows)[0]
    assert "not confirmed" in usage.lines(rows)[1]
    usage.clear()
    assert usage.totals() == []


def test_a_broken_answer_is_in_the_usage_file_because_it_costs_money(monkeypatch, tmp_path):
    monkeypatch.setenv("TORKO_LLM_USAGE_FILE", str(tmp_path / "usage.jsonl"))
    _calls(monkeypatch, [_Resp(200, {"candidates": [{}], "usageMetadata": {"promptTokenCount": 7}})])
    with pytest.raises(ValueError):
        llm.generate("m", "s", "b", "k", {})
    assert usage.totals()[0]["input"] == 7

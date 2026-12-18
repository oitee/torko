import pytest

from torko.llm import client as llm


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

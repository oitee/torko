from torko.enrich.tags import tag_embed


class _Resp:
    status_code = 200
    text = ""

    def __init__(self, n):
        self._n = n

    def json(self):
        return {"embeddings": [{"values": [1.0] + [0.0] * (tag_embed.DIMS - 1)} for _ in range(self._n)]}


def test_embed_batch_asks_again_after_a_dropped_connection(monkeypatch):
    calls = []

    def post(url, json, headers, timeout):
        calls.append(1)
        if len(calls) == 1:
            raise tag_embed.requests.ConnectionError("Connection reset by peer")
        return _Resp(len(json["requests"]))

    monkeypatch.setattr(tag_embed.requests, "post", post)
    monkeypatch.setattr(tag_embed.time, "sleep", lambda s: None)
    vectors = tag_embed.embed_batch(["a", "b"], "RETRIEVAL_DOCUMENT", "key")
    assert len(vectors) == 2
    assert len(calls) == 2

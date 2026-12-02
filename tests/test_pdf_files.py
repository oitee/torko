"""The file list of a sitting and the completeness rule (src/torko/ingest/pdf/files.py). No network."""
import json
from pathlib import Path

import pytest

from torko.ingest.pdf import files

DATA = Path(__file__).parent / "data" / "pdf"


def test_a_list_with_a_full_day_pdf_is_complete():
    listed = json.loads((DATA / "files_2026-08-12.json").read_text())
    assert files.is_complete(listed)
    assert files.full_day(listed)["fileName"] == "Full Day"


def test_the_hourly_pdfs_of_30_november_2026_are_not_complete():
    """On 1 December 2026 sansad.in listed 14 hourly PDFs of 30 November 2026 and no Full Day PDF."""
    listed = json.loads((DATA / "files_2026-11-30_on_2026-12-01.json").read_text())
    assert len(listed) == 14
    assert not files.is_complete(listed)
    assert not files.is_complete(listed[:13])


def test_an_empty_list_is_not_complete():
    assert not files.is_complete([])


def test_find_session_asks_the_sessions_in_order_and_stops_at_the_first_empty_one(monkeypatch):
    asked = []
    dates = {1: ["2024-07-02"], 2: ["2024-08-09"], 3: []}
    monkeypatch.setattr(files, "session_dates", lambda term, s: asked.append(s) or dates[s])
    assert files.find_session(18, "2024-08-09") == 2
    asked.clear()
    assert files.find_session(18, "2030-01-01") is None
    assert asked == [1, 2, 3]


def test_fetch_full_day_stops_when_there_is_no_full_day_pdf(monkeypatch, tmp_path):
    listed = json.loads((DATA / "files_2026-11-30_on_2026-12-01.json").read_text())
    monkeypatch.setattr(files, "file_list", lambda *a: listed)
    monkeypatch.setattr(files, "download", lambda *a: pytest.fail("an hourly PDF must never be downloaded"))
    with pytest.raises(files.NoFullDay):
        files.fetch_full_day(18, 8, "30/11/2026", tmp_path)


def test_a_file_that_changed_and_kept_its_name_is_downloaded_again(monkeypatch, tmp_path):
    """A read with the same text keeps the version, so the next read of the day uses the same folder."""
    class Answer:
        def __init__(self, content):
            self.content = content

        def raise_for_status(self):
            pass
    bodies = {"u1": b"old", "u2": b"new"}
    monkeypatch.setattr(files.requests, "get", lambda url, **kw: Answer(bodies[url]))
    files.download({"fileName": "Full Day", "fileUrl": "u1"}, tmp_path)
    assert files.download({"fileName": "Full Day", "fileUrl": "u2"}, tmp_path).read_bytes() == b"new"

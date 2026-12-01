"""The uncorrected PDF files of a sitting on sansad.in, and the rule that a sitting is complete.

Two sansad.in APIs:
    uncorrected-session-dates?lsno=18&sessionNo=8&locale=en
        the sitting dates of one session, newest first: ["2026-12-01", "2026-11-30", ...]. A session with no
        sitting gives []. On 1 December 2026, sessions 1 to 8 of term 18 had dates and session 9 had none.
    uncorrected-debate-pdfs?lsno=18&sessionNo=8&debateDate=30/11/2026&locale=en
        the PDF files of one sitting: [{"fileName": "11:00AM to 12:00PM", "fileType": "pdf", "fileUrl": "..."}].
        A complete day also has a file with the name "Full Day".

The rule: a sitting is complete when its file list has a Full Day PDF. A sitting with no Full Day PDF waits.
The package never reads the hourly PDFs.
"""
from __future__ import annotations

from pathlib import Path

import requests

API = "https://sansad.in/api_ls/debate"
TIMEOUT = 60
MAX_SESSIONS = 30   # a term has fewer sessions. The search stops at the first session with no date.


class NoFullDay(Exception):
    """The sitting has no Full Day PDF yet."""


def session_dates(term: int, session: int) -> list[str]:
    """The sitting dates of one session as yyyy-mm-dd, newest first. [] when the session has no sitting."""
    resp = requests.get(f"{API}/uncorrected-session-dates",
                        params={"lsno": term, "sessionNo": session, "locale": "en"}, timeout=TIMEOUT)
    resp.raise_for_status()
    return list(resp.json() or [])


def find_session(term: int, iso_date: str) -> int | None:
    """The session of a sitting date. It asks the sessions in order and stops at the first session with no date."""
    for session in range(1, MAX_SESSIONS + 1):
        dates = session_dates(term, session)
        if not dates:
            return None
        if iso_date in dates:
            return session
    return None


def file_list(term: int, session: int, date: str) -> list[dict]:
    """The PDF files of one sitting. date is dd/mm/yyyy, as the API wants it."""
    resp = requests.get(f"{API}/uncorrected-debate-pdfs",
                        params={"lsno": term, "sessionNo": session, "debateDate": date, "locale": "en"},
                        timeout=TIMEOUT)
    resp.raise_for_status()
    return list(resp.json() or [])


def full_day(files: list[dict]) -> dict | None:
    """The Full Day PDF of a file list, or None. This is the whole completeness rule."""
    found = [f for f in files if (f.get("fileName") or "").strip().lower() == "full day"]
    return found[0] if found else None


def is_complete(files: list[dict]) -> bool:
    return full_day(files) is not None


def download(item: dict, folder: Path) -> Path:
    """Download one PDF into folder. A file that is already there is not downloaded again."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{item['fileName'].strip().replace(':', '.')}.pdf"
    if not path.exists():
        resp = requests.get(item["fileUrl"], timeout=TIMEOUT * 2)
        resp.raise_for_status()
        path.write_bytes(resp.content)
    return path


def fetch_full_day(term: int, session: int, date: str, folder: Path) -> tuple[Path, dict]:
    """Download the Full Day PDF of a sitting. Returns its path and its file entry. Raises NoFullDay."""
    files = file_list(term, session, date)
    item = full_day(files)
    if item is None:
        raise NoFullDay(f"{date} (term {term}, session {session}) has {len(files)} PDF files and no Full Day PDF")
    return download(item, folder), item

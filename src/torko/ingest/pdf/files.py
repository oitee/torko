"""The uncorrected PDF files of a sitting on sansad.in, and the rule that a sitting is complete.

Two sansad.in APIs:
    uncorrected-session-dates?lsno=18&sessionNo=8&locale=en
        the sitting dates of one session, newest first: ["2026-12-01", "2026-11-30", ...]. A session with no
        sitting gives []. On 1 December 2026, sessions 1 to 8 of term 18 had dates and session 9 had none.
    uncorrected-debate-pdfs?lsno=18&sessionNo=8&debateDate=30/11/2026&locale=en
        the PDF files of one sitting: [{"fileName": "11:00AM to 12:00PM", "fileType": "pdf", "fileUrl": "..."}].
        A complete day also has a file with the name "Full Day".

A sitting is complete when its file list has a Full Day PDF. The daily job also reads a day that is not complete
(decision of 1 December 2026): with no Full Day PDF, it reads the hourly PDFs in time order. A later night reads the
day again when its file list changes. The fingerprint of a file list holds the name, the address, and the size of
each file, so a new file, a lost file, a new address, or a new size each give a new fingerprint.

sansad.in refuses a HEAD request (403). A GET of one byte answers 206 with "Content-Range: bytes 0-0/<size>".
"""
from __future__ import annotations

from pathlib import Path

import hashlib
import json
import re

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


def start_minutes(name: str) -> int | None:
    """The start of an hourly file in minutes after the morning, from its name: "11:00AM to 12:00PM" gives 660.

    A time before 8 in the morning is after midnight of the sitting day, so it gets 24 hours more:
    "12:00AM to 1:00AM" gives 1440. A name with no time gives None.
    """
    m = re.match(r"\s*(\d{1,2})[:.](\d{2})\s*([AP]M)", name or "", re.I)
    if not m:
        return None
    hour, minute, half = int(m.group(1)) % 12, int(m.group(2)), m.group(3).upper()
    total = (hour + (12 if half == "PM" else 0)) * 60 + minute
    return total + 24 * 60 if total < 8 * 60 else total


def day_files(files: list[dict]) -> list[dict]:
    """The files that the read of a day uses: the Full Day PDF alone, or else the hourly PDFs in time order.

    A file whose name has no time keeps its place after the files with a time.
    """
    full = full_day(files)
    if full is not None:
        return [full]
    return sorted(files, key=lambda f: (start_minutes(f.get("fileName")) is None,
                                        start_minutes(f.get("fileName")) or 0))


def file_size(url: str) -> int | None:
    """The size of a file in bytes, from a request for its first byte. None when the server gives no size."""
    resp = requests.get(url, headers={"Range": "bytes=0-0"}, timeout=TIMEOUT)
    resp.raise_for_status()
    m = re.search(r"/(\d+)\s*$", resp.headers.get("Content-Range", ""))
    if m:
        return int(m.group(1))
    return int(resp.headers["Content-Length"]) if resp.status_code == 200 and "Content-Length" in resp.headers else None


def with_sizes(files: list[dict], size=file_size) -> list[dict]:
    """The file list in the form that a sitting row stores: [{"name", "url", "size"}], in the order of sansad.in."""
    return [{"name": (f.get("fileName") or "").strip(), "url": f.get("fileUrl"), "size": size(f["fileUrl"])}
            for f in files]


def fingerprint(listed: list[dict]) -> str:
    """The sha256 of a file list from with_sizes. The order of the list does not count."""
    rows = sorted((f["name"], f["url"] or "", f["size"] if f["size"] is not None else -1) for f in listed)
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode("utf-8")).hexdigest()


def download(item: dict, folder: Path) -> Path:
    """Download one PDF into folder. A file that is already there is replaced, because sansad.in can change a file and
    keep its name."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{item['fileName'].strip().replace(':', '.')}.pdf"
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

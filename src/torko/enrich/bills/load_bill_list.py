"""Load the official list of government bills of sansad.in into pipeline.sansad_bills. No model.

    python -m torko.enrich.bills.load_bill_list

The daily job runs this step before the bill step. It fetches every page, makes one row of the records with the same
name and year, and replaces the whole table in one transaction. When sansad.in fails, or gives fewer records than it
announces, the old table stays, the log shows the error, and the step ends with success, so that the job goes on.

Only the bill step of the uncorrected PDF reads the list. With TORKO_DAILY_SOURCE=html the step stops at once.
"""
from __future__ import annotations

from datetime import date, datetime

import requests
from sqlalchemy import text

from torko.db.engine import get_engine
from torko.ingest.pdf import config
from torko.text_match import norm

API = "https://sansad.in/api_rs/legislation/getBills"
PAGE_SIZE = 100
TIMEOUT = 60
EMPTY_FILTERS = ("loksabha", "sessionNo", "billName", "house", "ministryName", "billCategory", "billStatus",
                 "introductionDateFrom", "introductionDateTo", "passedInLsDateFrom", "passedInLsDateTo",
                 "passedInRsDateFrom", "passedInRsDateTo")


class BillListError(Exception):
    """The answers of sansad.in are not a complete bill list."""


def fetch_page(page: int) -> dict:
    params = {**{name: "" for name in EMPTY_FILTERS}, "billType": "Government", "page": page, "size": PAGE_SIZE,
              "locale": "en", "sortOn": "billIntroducedDate", "sortBy": "desc"}
    resp = requests.get(API, params=params, timeout=TIMEOUT)
    resp.raise_for_status()
    return resp.json()


def fetch_all(get=fetch_page) -> list[dict]:
    """Every record of the list. An answer with fewer records than sansad.in announces raises BillListError."""
    first = get(1)
    meta = first["_metadata"]
    records = list(first["records"])
    for page in range(2, meta["totalPages"] + 1):
        records += get(page)["records"]
    if not records or len(records) != meta["totalElements"]:
        raise BillListError(f"{len(records)} records in {meta['totalPages']} pages, but sansad.in announces "
                            f"{meta['totalElements']}")
    return records


def parse_date(value: str | None) -> date | None:
    """The assent date has the form dd/mm/yyyy. The other dates have the form yyyy-mm-dd hh:mm:ss.s."""
    value = (value or "").strip()
    try:
        return datetime.strptime(value, "%d/%m/%Y").date() if "/" in value else date.fromisoformat(value[:10])
    except ValueError:
        return None


def bill_row(record: dict) -> dict:
    return {"name": " ".join(record["billName"].split()), "bill_year": record["billYear"],
            "house": record["billIntroducedInHouse"], "ministry": record["ministryName"],
            "introduced_on": parse_date(record["billIntroducedDate"]),
            "passed_ls_on": parse_date(record["billPassedInLSDate"]),
            "passed_rs_on": parse_date(record["billPassedInRSDate"]),
            "assented_on": parse_date(record["billAssentedDate"]), "status": record["status"]}


def merge_records(records: list[dict]) -> list[dict]:
    """One row for each name and year: the earliest introduction, the latest other dates, and the status and the
    House of the record that was introduced last."""
    merged: dict[tuple[str, int], dict] = {}
    for row in sorted(map(bill_row, records), key=lambda r: r["introduced_on"] or date.min):
        key = (norm(row["name"]), row["bill_year"])
        old = merged.get(key)
        if old is None:
            merged[key] = row
            continue
        for column in ("passed_ls_on", "passed_rs_on", "assented_on"):
            row[column] = max((d for d in (old[column], row[column]) if d), default=None)
        row["introduced_on"] = old["introduced_on"] or row["introduced_on"]
        merged[key] = row
    return list(merged.values())


def replace_list(conn, rows: list[dict]) -> None:
    conn.execute(text("DELETE FROM sansad_bills"))
    conn.execute(text("""
        INSERT INTO sansad_bills (name, bill_year, house, ministry, introduced_on, passed_ls_on, passed_rs_on,
                                  assented_on, status)
        VALUES (:name, :bill_year, :house, :ministry, :introduced_on, :passed_ls_on, :passed_rs_on, :assented_on,
                :status)"""), rows)


def main() -> None:
    cfg = config.load()
    if not cfg.reads_pdf:
        print(cfg.describe() + ". No bill list is needed.", flush=True)
        return
    try:
        records = fetch_all()
        rows = merge_records(records)
    except Exception as exc:   # sansad.in does not answer, or its answer changed: the job must go on
        print(f"ERROR: the bill list of sansad.in failed: {type(exc).__name__}: {exc}. The old list stays.", flush=True)
        return
    with get_engine().begin() as conn:
        replace_list(conn, rows)
    print(f"{len(records)} records of sansad.in, {len(rows)} bills after the merge.", flush=True)


if __name__ == "__main__":
    main()

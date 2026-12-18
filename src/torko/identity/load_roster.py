from __future__ import annotations

import sys
import time

import requests
from sqlalchemy import text

from torko.db.engine import get_engine

MEMBER_API = "https://sansad.in/api_ls/member"
# The member directory spans terms 1 to 18. The corpus starts at term 13, so members whose last term is earlier are skipped.
COVERED_TERMS = {13, 14, 15, 16, 17, 18}


# The list asks for one page that is larger than the whole list. Example: on 29 November 2026 the list had 5,427
# members, and an older value of this size was exactly 5,427. A new member after a by-election then fell off the page.
PAGE_SIZE = 10000


def members_of(payload: dict) -> list[dict]:
    """Return the members of one answer of the member list. Stop when the answer does not hold the whole list.

    The source gives the full count in metaDatasDto.totalElements. A page with fewer members than that count leaves
    out members with no error, so the function stops instead.
    """
    members = payload.get("membersDtoList") or []
    total = (payload.get("metaDatasDto") or {}).get("totalElements")
    if total is None:
        raise SystemExit("the member list gave no totalElements, so the job cannot check that the list is whole")
    if len(members) < int(total):
        raise SystemExit(f"the member list gave {len(members)} of {total} members. Raise PAGE_SIZE in load_roster.py")
    return members


# The waits before each new try when sansad.in does not answer. Example: on 3 December 2026 the list gave HTTP 500
# once, and the whole nightly job stopped at its first step.
RETRY_WAITS = (30, 120, 300)


class SourceDown(Exception):
    """sansad.in did not give the member list after all tries."""


def fetch_all_members(waits=None, sleep=time.sleep) -> list[dict]:
    waits = RETRY_WAITS if waits is None else waits
    errors = []
    for attempt in range(len(waits) + 1):
        try:
            resp = requests.get(MEMBER_API, params={"size": PAGE_SIZE, "page": 1}, timeout=60)
            resp.raise_for_status()
            return members_of(resp.json())
        except (requests.RequestException, ValueError) as exc:
            errors.append(f"{type(exc).__name__}: {exc}")
            if attempt < len(waits):
                print(f"member list: {errors[-1]}. Wait {waits[attempt]} s, then try again.", flush=True)
                sleep(waits[attempt])
    raise SourceDown("; ".join(errors))


def party_id(conn, code: str | None, name: str | None) -> int | None:
    code = (code or "").strip()
    if not code or code == "Not Available":
        return None
    return conn.execute(
        text(
            """
            INSERT INTO parties (code, name) VALUES (:code, :name)
            ON CONFLICT (code) DO UPDATE SET name = parties.name
            RETURNING id
            """
        ),
        {"code": code, "name": " ".join((name or code).split())},
    ).scalar_one()


def load(members: list[dict]) -> None:
    engine = get_engine()

    inserted_persons = 0
    inserted_speakers = 0
    skipped = 0

    with engine.begin() as conn:
        for m in members:
            last_ls = m.get("lastLoksabha")
            if last_ls not in COVERED_TERMS:
                skipped += 1
                continue

            name = (m.get("mpFirstLastName") or "").strip()
            sansad_id = m.get("mpsno")
            if not name or sansad_id is None:
                skipped += 1
                continue

            # DO UPDATE forces RETURNING to give the id on a conflict. xmax = 0 marks a new row.
            person_id = conn.execute(
                text(
                    """
                    INSERT INTO persons (name, sansad_id)
                    VALUES (:name, :sansad_id)
                    ON CONFLICT (sansad_id)
                    DO UPDATE SET name = EXCLUDED.name
                    RETURNING id, (xmax = 0) AS was_inserted
                    """
                ),
                {"name": name, "sansad_id": sansad_id},
            ).one()
            if person_id.was_inserted:
                inserted_persons += 1

            result = conn.execute(
                text(
                    """
                    INSERT INTO speakers
                        (person_id, lok_sabha_term, effective_from, name, party_id, constituency, source)
                    SELECT :person_id, :lok_sabha_term, ls.start_date, :name, :party_id, :constituency,
                           'sansad-last-term'
                    FROM lok_sabhas ls WHERE ls.number = :lok_sabha_term
                    ON CONFLICT (lok_sabha_term, person_id, effective_from) DO NOTHING
                    """
                ),
                {
                    "person_id": person_id.id,
                    "lok_sabha_term": last_ls,
                    "name": name,
                    "party_id": party_id(conn, m.get("partySname"), m.get("partyFname")),
                    "constituency": (m.get("constName") or "").strip() or None,
                },
            )
            inserted_speakers += result.rowcount

    print(f"members fetched : {len(members)}")
    print(f"persons  added  : {inserted_persons}")
    print(f"speakers added  : {inserted_speakers}")
    print(f"skipped (pre-13 / incomplete): {skipped}")


def main() -> None:
    # The stored list stays when the source is down. The job then knows no member who is new since the last good run.
    # A turn of such a member stays unattributed, and the next good run adds the member. An incomplete list still stops
    # the job (members_of), because that answer is wrong, not missing.
    try:
        members = fetch_all_members()
    except SourceDown as exc:
        print(f"WARNING: sansad.in did not give the member list ({exc}). The stored member list stays.", flush=True)
        return
    if not members:
        print("No members returned from the API; aborting.", file=sys.stderr)
        sys.exit(1)
    load(members)


if __name__ == "__main__":
    main()

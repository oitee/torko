import argparse
from pathlib import Path


from sqlalchemy import text

from torko.identity.alias_build import is_synthetic_code
from torko.db.engine import get_engine
from torko.ingest.debate_fetch import (
    _folded_key,
    is_crowd_label,
    is_presiding_label,
    split_by_speaker,
)
from torko.ingest.debate_fetch_legacy import looks_legacy, split_by_speaker_legacy
from torko.db.db_roster import load_db_roster
from torko.db.debate_store import read_debate_ids
from torko.jobs import status
from torko.identity.label_attribution import (
    build_unique_index, label_alias_person, normalize_label, resolve_label_to_person,
)


def person_id_lookup(engine) -> dict[str, int]:
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT sansad_id, id FROM persons WHERE sansad_id IS NOT NULL")
        ).fetchall()
    return {str(r.sansad_id): r.id for r in rows}


def alias_lookup(engine) -> dict[str, int]:
    # Empty when the table is not built yet, so a fresh database still runs.
    try:
        with engine.connect() as conn:
            rows = conn.execute(
                text("SELECT mp_code, person_id FROM mpcode_aliases")
            ).fetchall()
        return {str(r.mp_code): r.person_id for r in rows}
    except Exception:
        return {}


def label_alias_lookup(engine) -> dict[tuple[int, str], int]:
    # Empty when the table does not exist yet.
    try:
        with engine.connect() as conn:
            rows = conn.execute(
                text("SELECT loksabha, speaker_label, person_id FROM label_aliases")
            ).fetchall()
        return {(r.loksabha, r.speaker_label): r.person_id for r in rows}
    except Exception:
        return {}


def provisional_decision_lookup(engine) -> dict[tuple[int, object, str], int | None]:
    """The name corrections of the manual review of provisional sittings: (term, date, normalised label) -> person.

    A person of None means "this label names no person". Empty when the table does not exist yet. Any other database
    error stops the parse, because a parse with no corrections would lose them.
    """
    with engine.connect() as conn:
        if not conn.execute(text("SELECT to_regclass('pipeline.provisional_name_decisions')")).scalar():
            return {}
        rows = conn.execute(text(
            "SELECT term, sitting_date, label, person_id FROM provisional_name_decisions")).fetchall()
    return {(r.term, r.sitting_date, r.label): r.person_id for r in rows}


def review_person(source: str, person_id: int | None, name_source: str | None, key: tuple,
                  decisions: dict) -> tuple[int | None, str | None]:
    """Apply the name decision of the manual review of a day to one turn with no role. Returns (person, name source).

    The uncorrected text: the review has the last word on a label of that day, also "no person" (None).
    The corrected HTML text of a reviewed day (after the swap, pdf/corrected.py): a person of the review fills only a
    label that the parser left with no person. The member code of the HTML wins, and "no person" changes nothing.
    """
    if key not in decisions:
        return person_id, name_source
    if source == "uncorrected":
        return decisions[key], "review"
    if source == "html" and person_id is None and decisions[key] is not None:
        return decisions[key], "review"
    return person_id, name_source


def role_id_lookup(engine) -> dict[str, tuple[int, str]]:
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT id, code, kind FROM speaker_roles")).fetchall()
    return {r.code: (r.id, r.kind) for r in rows}


def parse_debate(raw_html: str, mp_list_raw: list[dict], db_roster: list[dict]) -> list[dict]:
    # Both readers return fully resolved segments. Do not run another resolve pass over them.
    if looks_legacy(raw_html):
        return split_by_speaker_legacy(raw_html, mp_list_raw, db_roster)
    return split_by_speaker(raw_html, mp_list_raw, db_roster)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None, help="cap debates processed, for a dry run")
    ap.add_argument(
        "--debate-ids-file",
        default=None,
        help="parse only the debates in this file (one debates.id per line). The speeches of "
             "other debates keep their ids. Then run populate_speeches.py with the same file",
    )
    ap.add_argument("--pending", action="store_true",
                    help="only the debates that the update job registered and did not parse yet (stage fetched)")
    args = ap.parse_args()
    if args.pending and args.debate_ids_file:
        raise SystemExit("use --pending or --debate-ids-file, not both")

    engine = get_engine()
    roster_cache: dict[int, list] = {}
    persons = person_id_lookup(engine)
    aliases = alias_lookup(engine)
    label_aliases = label_alias_lookup(engine)
    decisions = provisional_decision_lookup(engine)
    roles = role_id_lookup(engine)
    with engine.connect() as conn:
        roster_index = build_unique_index(
            {pid: name for pid, name in conn.execute(text("SELECT id, name FROM persons"))},
            _folded_key,
        )

    # Read ids first and fetch each body inside the loop. This keeps one raw_html in memory at a time.
    with engine.connect() as conn:
        query, params = "SELECT id FROM debates", {}
        if args.debate_ids_file:
            query += " WHERE id = ANY(:ids)"
            params["ids"] = read_debate_ids(args.debate_ids_file)
        elif args.pending:
            # An empty list selects no debate. It must never fall back to every debate.
            query += " WHERE id = ANY(:ids)"
            params["ids"] = status.pending_debates(conn, "parsed")
        query += " ORDER BY id"
        if args.limit:
            query += f" LIMIT {int(args.limit)}"
        debate_ids = [r[0] for r in conn.execute(text(query), params).fetchall()]

    print(f"{len(debate_ids)} debates to process", flush=True)

    total_turns = 0
    for n, debate_id in enumerate(debate_ids, 1):
        with engine.connect() as conn:
            row = conn.execute(
                text("SELECT id, loksabha, raw_html, mp_list_raw, source, debate_date FROM debates WHERE id = :i"),
                {"i": debate_id},
            ).one()

        if row.loksabha not in roster_cache:
            roster_cache[row.loksabha] = load_db_roster(row.loksabha)
        db_roster = roster_cache[row.loksabha]

        segments = parse_debate(row.raw_html, row.mp_list_raw, db_roster)

        values = []
        for seq, seg in enumerate(segments):
            role_id, role_kind = (None, None)
            if seg.get("roleCode") in roles:
                role_id, role_kind = roles[seg["roleCode"]]

            mp_code = seg.get("mpCode")
            person_id = persons.get(mp_code) if mp_code else None
            name_source = seg.get("nameSource")
            # Role turns and presiding or crowd labels must never inherit the code's person.
            if person_id is None and role_id is None and mp_code in aliases:
                label = seg.get("speakerLabel") or ""
                if not is_presiding_label(label) and not is_crowd_label(label):
                    person_id = aliases[mp_code]
                    name_source = "mpcode-alias"
            # A synthetic minister code (>=10000) names no one person, so use the turn's own label.
            if person_id is None and role_id is None and mp_code and is_synthetic_code(mp_code):
                pid = resolve_label_to_person(
                    seg.get("speakerLabel"), roster_index, _folded_key,
                    is_presiding_label, is_crowd_label,
                )
                if pid is not None:
                    person_id = pid
                    name_source = "minister-name"
            # A provisional debate of the uncorrected PDF has no member anchors. Its label is matched with all person
            # names, as the minister rule above does, before label_aliases.
            if person_id is None and role_id is None and row.source == "uncorrected" and seg.get("speakerLabel"):
                pid = resolve_label_to_person(
                    seg.get("speakerLabel"), roster_index, _folded_key,
                    is_presiding_label, is_crowd_label,
                )
                if pid is not None:
                    person_id = pid
                    name_source = "pdf-label"
            # A label that the parser could not link, but that label_aliases links
            # to one member for this term. Used last, so it never overrides the parser.
            if person_id is None and role_id is None:
                pid = label_alias_person(
                    label_aliases, row.loksabha, seg.get("speakerLabel"),
                    is_presiding_label, is_crowd_label,
                )
                if pid is not None:
                    person_id = pid
                    name_source = "label-alias"
            if decisions and role_id is None:
                key = (row.loksabha, row.debate_date, normalize_label(seg.get("speakerLabel")))
                person_id, name_source = review_person(row.source, person_id, name_source, key, decisions)
            values.append({
                "debate_id": row.id,
                "seq": seq,
                "speaker_label": seg.get("speakerLabel"),
                "mp_code": mp_code,
                "person_id": person_id,
                "role_id": role_id,
                "role_kind": role_kind,
                "name_source": name_source,
                "text": seg["text"],
                "word_count": len(seg["text"].split()),
                "char_count": len(seg["text"]),
            })

        # Delete even when values is empty, so a debate that now parses to zero turns loses its old rows.
        with engine.begin() as conn:
            # The delete invalidates speeches: they span the old turns. Re-run populate_speeches.py afterwards.
            conn.execute(
                text("UPDATE turns SET speech_id = NULL WHERE debate_id = :debate_id"),
                {"debate_id": row.id},
            )
            conn.execute(
                text("DELETE FROM speeches WHERE debate_id = :debate_id"),
                {"debate_id": row.id},
            )
            conn.execute(
                text("DELETE FROM turns WHERE debate_id = :debate_id"),
                {"debate_id": row.id},
            )
            if values:
                conn.execute(
                    text(
                        """
                        INSERT INTO turns
                            (debate_id, seq, speaker_label, mp_code, person_id,
                             role_id, role_kind, name_source, text, word_count, char_count)
                        VALUES
                            (:debate_id, :seq, :speaker_label, :mp_code, :person_id,
                             :role_id, :role_kind, :name_source, :text, :word_count, :char_count)
                        """
                    ),
                    values,
                )
                total_turns += len(values)

        if n % 500 == 0:
            print(f"  {n}/{len(debate_ids)} debates, {total_turns} turns so far", flush=True)

    print(f"done: {len(debate_ids)} debates, {total_turns} turns", flush=True)
    print(
        "\nSPEECHES ARE NOW EMPTY FOR EVERY DEBATE TOUCHED ABOVE. This is deliberate --\n"
        "a speech is a grouping over turns and cannot survive the turns being replaced.\n"
        "Re-run:  python3 -u src/torko/ingest/populate_speeches.py\n"
        "Then:    python3 -u src/torko/ingest/populate_speeches.py --verify   (must exit 0)",
        flush=True,
    )


if __name__ == "__main__":
    main()

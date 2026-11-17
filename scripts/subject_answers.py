"""Read and add the stored answers of the subject steps: the join step and the chain step (the table
subject_pair_answers), and the label step (the table subject_labels).

Each answer says whether two groups of entity names are one specific subject. A group is keyed by its entity name IDs,
sorted and joined by spaces. The table only takes new rows. When the rows of one pair disagree, `different` wins:
a wrong join puts two subjects on one page, and that is worse than two pages for one subject.
"""
from __future__ import annotations

QUESTIONS = ("join", "chain")
DECISIONS = ("same", "different")
COLUMNS = ("name_ids_a", "name_ids_b", "question", "decision", "confidence", "centre_distance")


def ordered(a: str, b: str) -> tuple[str, str]:
    """The two keys of a pair in byte order, as the table stores them. The same order as COLLATE "C" in SQL."""
    if a == b:
        raise ValueError(f"a pair needs two different groups, not {a!r} twice")
    return (a, b) if a < b else (b, a)


def check_row(row: dict) -> list[str]:
    """The problems of one row before it goes into the table. An empty list means that the row is good."""
    problems = []
    for k in ("name_ids_a", "name_ids_b"):
        parts = str(row.get(k, "")).split(" ")
        if not all(p.isdigit() for p in parts):
            problems.append(f"{k} is not a list of name IDs: {row.get(k)!r}")
        elif parts != sorted(parts, key=int) or len(set(parts)) != len(parts):
            problems.append(f"{k} is not sorted, or holds an ID twice: {row.get(k)!r}")
    if row.get("name_ids_a") == row.get("name_ids_b"):
        problems.append("the two groups are the same group")
    if row.get("question") not in QUESTIONS:
        problems.append(f"unknown question {row.get('question')!r}")
    if row.get("decision") not in DECISIONS:
        problems.append(f"unknown decision {row.get('decision')!r}")
    if row.get("confidence") not in (None, "high", "low"):
        problems.append(f"unknown confidence {row.get('confidence')!r}")
    return problems


def decisions(rows: list[dict]) -> dict[frozenset, str]:
    """frozenset of the two keys -> the decision of the pair. `different` wins over `same`."""
    out = {}
    for r in rows:
        pair = frozenset((r["name_ids_a"], r["name_ids_b"]))
        if out.get(pair) != "different":
            out[pair] = r["decision"]
    return out


def read_rows(conn) -> list[dict]:
    """All rows of the table, in the order of their IDs."""
    from sqlalchemy import text
    rows = conn.execute(text(f"SELECT {', '.join(COLUMNS)} FROM subject_pair_answers ORDER BY id")).mappings()
    return [dict(r) for r in rows]


def add_rows(conn, rows: list[dict], prompt_version: str, model_id: int | None = None) -> int:
    """Add each row whose pair has no row with the same question and decision. Returns the count of added rows.
    A row may hold imported_from and carried_from. The caller owns the transaction: use engine.begin()."""
    from sqlalchemy import text
    bad = [(r, p) for r in rows for p in check_row(r)]
    if bad:
        raise ValueError(f"{len(bad)} problems, for example {bad[0][1]} in {bad[0][0]!r}")
    added = 0
    for r in rows:
        a, b = ordered(r["name_ids_a"], r["name_ids_b"])
        added += conn.execute(text("""
            INSERT INTO subject_pair_answers (name_ids_a, name_ids_b, question, decision, confidence, centre_distance,
                                              model_id, prompt_version, imported_from, carried_from)
            SELECT :a, :b, :question, :decision, :confidence, :centre_distance, :model_id, :prompt_version,
                   :imported_from, :carried_from
            WHERE NOT EXISTS (SELECT 1 FROM subject_pair_answers
                              WHERE name_ids_a = :a AND name_ids_b = :b AND question = :question
                                AND decision = :decision)"""),
            {"a": a, "b": b, "question": r["question"], "decision": r["decision"],
             "confidence": r.get("confidence"), "centre_distance": r.get("centre_distance"),
             "model_id": model_id, "prompt_version": prompt_version,
             "imported_from": r.get("imported_from"), "carried_from": r.get("carried_from")}).rowcount
    return added


# ---------- the labels of subjects (the table subject_labels) ----------

LABEL_SOURCES = ("llm", "llm_relabel")


def check_label_row(row: dict) -> list[str]:
    """The problems of one label row before it goes into the table. An empty list means that the row is good."""
    problems = []
    parts = str(row.get("subject_key", "")).split(" ")
    if len(parts) < 2 or not all(p.isdigit() for p in parts):
        problems.append(f"subject_key is not a list of 2 or more name IDs: {row.get('subject_key')!r}")
    elif parts != sorted(parts, key=int) or len(set(parts)) != len(parts):
        problems.append(f"subject_key is not sorted, or holds an ID twice: {row.get('subject_key')!r}")
    label = str(row.get("label", ""))
    if not label.strip():
        problems.append("an empty label")
    if any(c in label for c in "\t\r\n"):
        problems.append(f"a tab or a line break in the label {label[:40]!r}")
    if row.get("source") not in LABEL_SOURCES:
        problems.append(f"unknown source {row.get('source')!r}")
    return problems


def latest_labels(rows: list[dict]) -> dict[str, tuple[str, str]]:
    """subject_key -> (label, source) of the newest row. rows: in the order of their IDs."""
    return {r["subject_key"]: (r["label"], r["source"]) for r in rows}


def read_label_rows(conn) -> list[dict]:
    """All rows of the table subject_labels, in the order of their IDs."""
    from sqlalchemy import text
    rows = conn.execute(text("SELECT subject_key, label, source FROM subject_labels ORDER BY id")).mappings()
    return [dict(r) for r in rows]


def add_labels(conn, rows: list[dict], prompt_version: str, model_id: int | None = None) -> int:
    """Add each label that is not already the newest label of its subject_key. Returns the count of added rows.
    A row may hold imported_from and carried_from. The caller owns the transaction: use engine.begin()."""
    from sqlalchemy import text
    bad = [(r, p) for r in rows for p in check_label_row(r)]
    if bad:
        raise ValueError(f"{len(bad)} problems, for example {bad[0][1]} in {bad[0][0]!r}")
    newest = latest_labels(read_label_rows(conn))
    added = 0
    for r in rows:
        if newest.get(r["subject_key"], (None,))[0] == r["label"]:
            continue
        conn.execute(text("""
            INSERT INTO subject_labels (subject_key, label, source, model_id, prompt_version, imported_from, carried_from)
            VALUES (:k, :label, :source, :model_id, :prompt_version, :imported_from, :carried_from)"""),
            {"k": r["subject_key"], "label": r["label"], "source": r["source"], "model_id": model_id,
             "prompt_version": prompt_version, "imported_from": r.get("imported_from"),
             "carried_from": r.get("carried_from")})
        newest[r["subject_key"]] = (r["label"], r["source"])
        added += 1
    return added

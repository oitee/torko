"""Keep the stored subject answers of a group that only gained close names (the sort step after new speeches).

The stored answers of the subject steps are keyed by a set of entity name IDs:
- the table subject_pair_answers: a pair of units (a unit is a group of names, see subject_join.py).
- the tables subject_labels, new_tag_answers, and new_tag_decisions: a subject (one or more joined units).
- the table subject_parents: a subject key.
When new speeches add one name to a group, the set of names changes, and the stored answers stop matching.
This script finds the new units that only gained close names, and copies their answers to the new keys.

Rule for a unit. A new unit keeps the answers of an old unit only when all of these are true:
1. The new unit holds every name of exactly one old unit.
2. Each added name was in no old unit.
3. Each added name has a cosine distance to the centre of the old unit of MAX_DIST or less.
   The centre is the normalised mean of the vectors of the old names.
4. The added names are MAX_GROWTH (50%) or less of the old names.
Every other new unit is changed, and steps 9 to 12 treat it as new.

Rule for a subject. A new subject key replaces an old one when each unit of the old subject is unchanged or kept by the
unit rule, and the added names are MAX_GROWTH or less of the old names. The new key assumes that the join step adds
no other unit to the subject. If it does, the copied answers match nothing and do no harm.

Copies are added. No stored answer is deleted. A copied pair answer gets the prompt version `carry` and the old pair
in carried_from.

The old units and the old subjects come from the newest set of the table subject_units. src/torko/enrich/subjects/load_subjects.py
saves that set when it loads the subjects. The centres of the old units come from the vectors in entity_names.
The new units come from the cache file of src/torko/enrich/subjects/subject_join.py candidates.

    source .venv/bin/activate && set -a && source .env && set +a
    python -m torko.enrich.subjects.subject_join candidates --cache <new.pkl>         # after stage 5 (step 7)
    python -m torko.enrich.subjects.subject_carry sort --new <new.pkl>                # report only
    python -m torko.enrich.subjects.subject_carry sort --new <new.pkl> --apply        # copy the answers
"""
from __future__ import annotations

import argparse
import csv
import pickle
import random
from collections import Counter
from datetime import date
from pathlib import Path


from torko.enrich.subjects.subject_join import RESULTS, read_labels, stored_rows, unit_key

MAX_DIST = 0.10
MAX_GROWTH = 0.5
SAME, KEPT, FAR, GREW, CHANGED = "same", "kept", "far", "grew", "changed"


# ---------- pure functions ----------

def growth_ok(n_old: int, n_added: int, max_growth: float = MAX_GROWTH) -> bool:
    return n_added <= max_growth * n_old


def classify_units(old_units: list, new_units: list, dist, max_dist: float = MAX_DIST,
                   max_growth: float = MAX_GROWTH) -> list:
    """old_units, new_units: lists of name ID lists. dist(old index, name ID) -> cosine distance to the old centre.
    Return one dict per new unit: status, old (old unit index or None), added (list of (name ID, distance))."""
    owner = {m: i for i, u in enumerate(old_units) for m in u}
    old_keys = {unit_key(u): i for i, u in enumerate(old_units)}
    out = []
    for u in new_units:
        if unit_key(u) in old_keys:
            out.append({"status": SAME, "old": old_keys[unit_key(u)], "added": []})
            continue
        names = set(u)
        olds = {owner[m] for m in u if m in owner}
        full = [i for i in olds if set(old_units[i]) <= names]
        if len(olds) != 1 or len(full) != 1:
            out.append({"status": CHANGED, "old": None, "added": []})
            continue
        i = full[0]
        added = [(m, dist(i, m)) for m in sorted(names - set(old_units[i]))]
        if not growth_ok(len(old_units[i]), len(added), max_growth):
            status = GREW
        elif any(d > max_dist for _, d in added):
            status = FAR
        else:
            status = KEPT
        out.append({"status": status, "old": i, "added": added})
    return out


def unit_map(old_units: list, new_units: list, results: list) -> dict:
    """Old unit key -> new unit key, for the units with the status same or kept."""
    return {unit_key(old_units[r["old"]]): unit_key(u) for u, r in zip(new_units, results) if r["status"] in (SAME, KEPT)}


def carry_subjects(old_subjects: dict, old_units: list, umap: dict, max_growth: float = MAX_GROWTH) -> tuple[dict, Counter]:
    """old_subjects: old subject key -> list of name IDs. Return (old subject key -> new subject key, counts by reason).
    An old subject is the union of its old units. Each of them must be in umap."""
    by_name = {m: unit_key(u) for u in old_units for m in u}
    out, why = {}, Counter()
    for key, names in old_subjects.items():
        ukeys = {by_name.get(m) for m in names}
        if None in ukeys:
            why["a name is in no old unit"] += 1
            continue
        if any(k not in umap for k in ukeys):
            why["a unit changed"] += 1
            continue
        new_names = sorted({int(m) for k in ukeys for m in umap[k].split()})
        if not growth_ok(len(names), len(new_names) - len(names), max_growth):
            why["grew too much"] += 1
            continue
        new_key = " ".join(map(str, new_names))
        why["same" if new_key == key else "kept"] += 1
        out[key] = new_key
    return out, why


def copy_pair_rows(rows: list, umap: dict) -> list:
    """rows: dicts with name_ids_a and name_ids_b. Return a copy under the new keys of each row whose two units are both
    in umap with a changed key on at least one side, and whose new pair has no row yet."""
    have = {frozenset((r["name_ids_a"], r["name_ids_b"])) for r in rows}
    out = []
    for r in rows:
        a, b = umap.get(r["name_ids_a"]), umap.get(r["name_ids_b"])
        if a is None or b is None or (a == r["name_ids_a"] and b == r["name_ids_b"]):
            continue
        if frozenset((a, b)) in have:
            continue
        have.add(frozenset((a, b)))
        out.append(dict(r, name_ids_a=a, name_ids_b=b))
    return out


def copy_answer_rows(rows: list, umap: dict) -> list:
    """The copies of the stored pair answers under the new keys, for each question and decision apart.
    Each copy holds the old pair in carried_from."""
    from torko.enrich.subjects.subject_answers import ordered
    out = []
    for key in sorted({(r["question"], r["decision"]) for r in rows}):
        group = [r for r in rows if (r["question"], r["decision"]) == key]
        old = {id(r): r for r in group}
        for c in copy_pair_rows([dict(r, _old=id(r)) for r in group], umap):
            src = old[c.pop("_old")]
            a, b = ordered(c["name_ids_a"], c["name_ids_b"])
            out.append(dict(c, name_ids_a=a, name_ids_b=b,
                            carried_from=f"{src['name_ids_a']}|{src['name_ids_b']}"))
    return out


def copied_labels(rows: list, smap: dict) -> tuple[list, list]:
    """The copies of the stored labels under the new subject keys, and the old key of each copy."""
    old_of = {}
    for r in rows:
        new = smap.get(r["subject_key"])
        if new is not None and new != r["subject_key"]:
            old_of.setdefault(new, r["subject_key"])
    copies = copy_keyed_rows(rows, smap, "subject_key")
    return copies, [old_of[c["subject_key"]] for c in copies]


def copy_keyed_rows(rows: list, smap: dict, col: str = "name_ids") -> list:
    """rows: dicts keyed by a subject key in col. Return a copy under the new key of each row whose key changed,
    when the new key has no row yet."""
    have = {r[col] for r in rows}
    out = []
    for r in rows:
        new = smap.get(r[col])
        if new is None or new == r[col] or new in have:
            continue
        have.add(new)
        out.append(dict(r, **{col: new}))
    return out


def centres(units: list, mat, ids: list):
    """The normalised mean vector of each unit. mat: normalised vectors, one row for each name ID of ids."""
    import numpy as np
    pos = {m: i for i, m in enumerate(ids)}
    cen = np.stack([mat[[pos[m] for m in u]].mean(0) for u in units])
    return cen / np.linalg.norm(cen, axis=1, keepdims=True)


# ---------- files and database ----------

def add_review_copies(conn, rows_by_table: dict[str, list[dict]]) -> int:
    """Insert the copied rows of new_tag_answers and new_tag_decisions. A copied answer gets the prompt version
    `carry`. Each row keeps the old key in carried_from. Returns the count of rows."""
    from sqlalchemy import text
    n = 0
    for t, rows in rows_by_table.items():
        for r in rows:
            r = {k: v for k, v in r.items() if k not in ("id", "created_at")}
            if t == "new_tag_answers":
                r.update(prompt_version="carry", imported_from=None)
            cols = list(r)
            conn.execute(text(f"INSERT INTO pipeline.{t} ({', '.join(cols)}) VALUES "
                              f"({', '.join(':' + c for c in cols)})"), r)
            n += 1
    return n


def sort(args) -> None:
    import numpy as np
    from sqlalchemy import text
    from torko.db.engine import get_engine
    from torko.enrich.subjects.subject_answers import read_unit_rows, unit_record
    from torko.enrich.subjects.subject_groups import load_vectors
    new = pickle.load(args.new.open("rb"))
    new_units = new["units"]
    with get_engine().connect() as conn:
        unit_rows = read_unit_rows(conn)
        if not unit_rows:
            raise SystemExit("the table subject_units holds no units. src/torko/enrich/subjects/load_subjects.py saves them.")
        old_units, old_subjects = unit_record(unit_rows)
        owner = {m for u in old_units for m in u}
        extra = sorted({m for u in new_units for m in u if m not in owner})
        vec = dict(zip(extra, load_vectors(conn, extra))) if extra else {}
        cen = centres(old_units, load_vectors(conn, sorted(owner)), sorted(owner))
        known = {m for m in owner if m not in new["info"]}
        old_names = dict(conn.execute(text("SELECT id, name FROM entity_names WHERE id = ANY(:ids)"),
                                      {"ids": sorted(known)}).fetchall()) if known else {}
    print(f"old units {len(old_units)}, old subjects {len(old_subjects)} (the newest set of subject_units)")

    def dist(i, m):
        return float(1.0 - cen[i] @ vec[m]) if m in vec else 2.0

    results = classify_units(old_units, new_units, dist, args.max_dist, args.max_growth)
    umap = unit_map(old_units, new_units, results)
    smap, why = carry_subjects(old_subjects, old_units, umap, args.max_growth)
    counts = Counter(r["status"] for r in results)
    print(f"new units {len(new_units)}: " + ", ".join(f"{k} {counts[k]}" for k in (SAME, KEPT, FAR, GREW, CHANGED)))
    print(f"old subjects {len(old_subjects)}: " + ", ".join(f"{k} {v}" for k, v in why.most_common()))
    info = {**{m: (n,) for m, n in old_names.items()}, **new["info"]}
    tag = args.tag or date.today().isoformat()
    report = RESULTS / f"carry_units_{tag}.tsv"
    with report.open("w", newline="") as f:
        w = csv.writer(f, delimiter="\t")
        w.writerow(["status", "old_names", "added_names", "new_key"])
        for u, r in zip(new_units, results):
            if r["status"] in (KEPT, FAR, GREW):
                w.writerow([r["status"], " | ".join(info[m][0] for m in old_units[r["old"]]),
                            " | ".join(f"{info[m][0]} ({d:.3f})" for m, d in r["added"]), unit_key(u)])
    print(f"report: {report}")
    rng = random.Random(5)
    for status in (FAR, GREW, KEPT):
        rows = [(u, r) for u, r in zip(new_units, results) if r["status"] == status]
        print(f"\n--- sample of {status} ({len(rows)})")
        for u, r in rng.sample(rows, min(args.sample, len(rows))):
            print("  old: " + "; ".join(info[m][0] for m in old_units[r["old"]])[:160])
            print("  add: " + "; ".join(f"{info[m][0]} ({d:.3f})" for m, d in r["added"])[:160])
    new_p = copy_answer_rows(stored_rows(), umap)
    lrows = [{"subject_key": k, "label": label, "source": source} for k, (label, source) in read_labels().items()]
    new_l = [dict(r, carried_from=old) for r, old in zip(*copied_labels(lrows, smap))]
    with get_engine().connect() as conn:
        review_rows = {t: [dict(r._mapping) for r in conn.execute(text(
            f"SELECT DISTINCT ON (subject_key) * FROM pipeline.{t} ORDER BY subject_key, id DESC"))]
            for t in ("new_tag_answers", "new_tag_decisions")}
    new_r = {t: [dict(r, carried_from=r["carried_from_key"]) for r in copy_keyed_rows(
                 [dict(x, carried_from_key=x["subject_key"]) for x in rows], smap, "subject_key")]
             for t, rows in review_rows.items()}
    for rows in new_r.values():
        for r in rows:
            r.pop("carried_from_key")
    moved = {k: v for k, v in smap.items() if k != v}
    kinds = Counter(f"{r['question']} {r['decision']}" for r in new_p)
    print(f"\ncopies: pair answers {len(new_p)} ({', '.join(f'{k} {n}' for k, n in sorted(kinds.items())) or 'none'}), "
          f"labels {len(new_l)}, tag answers {len(new_r['new_tag_answers'])}, tag decisions "
          f"{len(new_r['new_tag_decisions'])}, parent rows up to {len(moved)}")
    if not args.apply:
        print("report only. Add --apply to copy the answers.")
        return
    from torko.enrich.subjects.subject_answers import add_rows
    from torko.enrich.subjects.subject_answers import add_labels
    with get_engine().begin() as conn:
        n_pairs = add_rows(conn, new_p, "carry")
        n_labels = add_labels(conn, new_l, "carry")
        n_reviews = add_review_copies(conn, new_r)
        n = 0
        for a, b in moved.items():
            n += conn.execute(text("""INSERT INTO subject_parents (subject_key, parent_tag_id, parent_p, options, raw,
                warnings, decided_by, tag_set_version, decided_at)
                SELECT :new, parent_tag_id, parent_p, options, raw, warnings, decided_by, tag_set_version, decided_at
                FROM subject_parents WHERE subject_key = :old ON CONFLICT (subject_key) DO NOTHING"""),
                {"new": b, "old": a}).rowcount
    print(f"applied. pair answers copied {n_pairs}, labels copied {n_labels}, tag answers and decisions copied "
          f"{n_reviews}, parent rows copied {n}.")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["sort"])
    ap.add_argument("--new", type=Path, required=True, help="the cache file of src/torko/enrich/subjects/subject_join.py candidates")
    ap.add_argument("--max-dist", type=float, default=MAX_DIST)
    ap.add_argument("--max-growth", type=float, default=MAX_GROWTH)
    ap.add_argument("--sample", type=int, default=15)
    ap.add_argument("--tag", help="suffix of the report and the backups (default: today)")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()
    sort(args)


if __name__ == "__main__":
    main()

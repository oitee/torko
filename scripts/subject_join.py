"""Join small subject groups that are one specific subject (step 2 after scripts/subject_groups.py).

A unit is a group of 2 or more names from subject_groups.py, or a single name with 2 or more speeches.
The centre of a unit is the normalised mean of its name vectors.
Candidate pairs: for each unit, its 5 nearest units by centre, when the cosine distance is below --max-dist.

Subcommands:
  candidates  Build the units and the candidate pairs. Write results/join_candidates_v1.tsv and a cache file.
  jobs        Write batch files for an LLM judge (approach C) to a folder outside the repository. With --cache, a pair
              that an earlier run answered (data/joins_v1.tsv, data/cannot_links_v1.tsv) gets no job.
  approach-a  Join the units of every pair with a centre distance below t, for several t. Score each t
              with the labelled name pairs of tags/subject_groups/eval/.
  ingest      Read the LLM answers (approach C), validate them, and write results/join_llm_v1.tsv. With --cache, the
              earlier answers of the pairs that got no job are added, with the confidence `reused`.
  export-joins  Write the same answers to data/joins_v1.tsv and the different answers to data/join_differents_v1.tsv,
              keyed by the entity name IDs of each unit, so that a later build does not depend on the pair IDs of one
              candidate run, and `jobs --cache` asks no answered pair again.
  subjects    Join the units of every pair in data/joins_v1.tsv. Write results/subjects_v1.tsv with one row per subject.
  label-jobs  Write batch files for an LLM that writes a clean label for each subject with 2 or more names. A subject
              whose exact set of names has a stored label gets no job. The job subjects go to
              results/label_subjects_v1.tsv.
  chain-jobs  Write batch files for an LLM that judges every pair of units inside a chain of 3 or more units
              that no earlier answer judged directly (the chain guard).
  chain-ingest  Read the chain answers. Write data/cannot_links_v1.tsv: every pair of units inside one joined subject
              that an answer (the join run or the chain run) called different. `subjects` never joins across such a pair.
              The same answers of the chain run go to data/chain_sames_v1.tsv. chain-jobs asks no pair in either file.
  labels-ingest  Read the LLM labels. Write data/subject_labels_v1.tsv, keyed by the entity name IDs of each subject.
              --folder holds the label answers for the subjects of results/label_subjects_v1.tsv. --relabels holds a
              TSV (subject_id, label) for subjects of results/subjects_v1.tsv. A stored label stays, unless a new
              label replaces it for the same set of names.
  final       Write results/subjects_final_v1.tsv: one row per subject with its label, parent tag, names, and speech IDs.
  compare     Score approach A (each limit t) and approach C on the labelled candidate pairs of
              tags/subject_groups/eval/ (join_labels_A.tsv, join_labels_B.tsv). Gold = pairs where both labels agree.
              Each gold pair counts for the candidate pairs of its distance band of 0.02.
  recheck     Ask a model again about a sample of stored answers (data/joins_v1.tsv and data/join_differents_v1.tsv),
              and compare. --run NAME names the run folder runs/NAME/, which git ignores. The first call draws the
              sample (--sample N, half `same` and half `different`) into runs/NAME/pairs.tsv. Each later call asks the
              same pairs. --judge llm or --judge decision chooses the model. --dry-run prints the counts and calls
              no model. The command never changes a stored answer.
It reads the database only. Only `recheck` calls a model, and it writes only into its run folder.

    source .venv/bin/activate && set -a && source .env && set +a
    python3 scripts/subject_join.py candidates --cache /tmp/units.pkl
    python3 scripts/subject_join.py recheck --run recheck_2026-11-17 --sample 50 --judge llm --dry-run
"""
from __future__ import annotations

import argparse
import csv
import json
import pickle
import random
import re
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.subject_groups import EXCLUDED_TYPES, find, group_with_guard, knn, load_names, load_vectors
from scripts.subject_groups_eval import BIN, EVAL_DIR, bin_pairs, edges_for, read_gold, score

RESULTS = Path(__file__).resolve().parent.parent / "tags" / "subject_groups" / "results"
JOINS = RESULTS.parent / "data" / "joins_v1.tsv"
D_GROUP, MAX_GROUP = 0.10, 15
N_NEAR = 5
MAX_DIST = 0.18
MAX_JOINED = 40
SHOW_NAMES = 12
JOB_BYTES = 14000
DECISIONS = ("same", "different")
REUSED = "reused"  # the confidence of an answer that ingest --cache copied from a stored row


def unit_line(names: list) -> str:
    """names: list of (name, speeches), most speeches first. Show at most SHOW_NAMES names."""
    shown = "; ".join(f"{n} ({s})" for n, s in names[:SHOW_NAMES])
    more = len(names) - SHOW_NAMES
    return shown + (f"; (+{more} more names)" if more > 0 else "")


def join_units(n_units: int, pairs: list, sizes: list, max_joined: int = MAX_JOINED, cannot: set | None = None) -> list:
    """pairs: (a, b, dist) to join, nearest first. Union-find over unit indexes.
    A join is skipped when the joined subject would have more than max_joined names, or when any pair of units
    across the two subjects is in cannot (a set of frozensets of two unit indexes that an answer called different).
    Return a list of subjects (lists of unit indexes)."""
    parent = list(range(n_units))
    names = list(sizes)
    members = {i: [i] for i in range(n_units)}
    cannot = cannot or set()

    def root(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b, _ in sorted(pairs, key=lambda p: p[2]):
        ra, rb = root(a), root(b)
        if ra == rb or names[ra] + names[rb] > max_joined:
            continue
        if cannot and any(frozenset((x, y)) in cannot for x in members[ra] for y in members[rb]):
            continue
        parent[rb] = ra
        names[ra] += names[rb]
        members[ra] += members.pop(rb)
    out = defaultdict(list)
    for i in range(n_units):
        out[root(i)].append(i)
    return list(out.values())


def build_units(conn) -> dict:
    """Group the names and keep the units. Return ids, neigh, mat (normalised vectors in the order of ids), sp (name ->
    speech count), info (name -> (name, type, tag)) and units (lists of name IDs, most speeches first)."""
    from sqlalchemy import text
    names = [r for r in load_names(conn) if r[2] not in EXCLUDED_TYPES and r[4]]
    ids = sorted(r[0] for r in names)
    neigh = knn(conn, ids, 15)
    mat = load_vectors(conn, ids)
    sp = dict(conn.execute(text("""SELECT entity_name_id, count(DISTINCT speech_id) FROM speech_items
        WHERE kept AND source IN ('llm', 'dictionary') AND entity_name_id IS NOT NULL GROUP BY 1""")).fetchall())
    info = {r[0]: (r[1], r[2], r[3]) for r in names}
    groups = group_with_guard(ids, edges_for(neigh, 15, True), D_GROUP, MAX_GROUP)
    units = [sorted(g, key=lambda m: (-sp.get(m, 0), info[m][0])) for g in groups
             if len(g) >= 2 or sum(sp.get(m, 0) for m in g) >= 2]
    return {"ids": ids, "neigh": neigh, "mat": mat, "sp": sp, "info": info, "units": units}


def build(args) -> None:
    import numpy as np
    from db import get_engine
    with get_engine().connect() as conn:
        b = build_units(conn)
    ids, neigh, mat, sp, info, units = b["ids"], b["neigh"], b["mat"], b["sp"], b["info"], b["units"]
    pos = {m: i for i, m in enumerate(ids)}
    cen = np.stack([mat[[pos[m] for m in u]].mean(0) for u in units])
    cen /= np.linalg.norm(cen, axis=1, keepdims=True)
    pairs = {}
    for s in range(0, len(units), 2000):
        sim = cen[s:s + 2000] @ cen.T
        sim[np.arange(sim.shape[0]), np.arange(s, s + sim.shape[0])] = -2.0
        top = np.argpartition(-sim, N_NEAR, axis=1)[:, :N_NEAR]
        for r in range(sim.shape[0]):
            for j in top[r]:
                d = float(1.0 - sim[r, j])
                if d < args.max_dist:
                    pairs[tuple(sorted((s + r, int(j))))] = d
    with args.cache.open("wb") as f:
        pickle.dump({"ids": ids, "neigh": neigh, "info": info, "sp": sp, "units": units,
                     "pairs": sorted((a, b, d) for (a, b), d in pairs.items())}, f)
    RESULTS.mkdir(parents=True, exist_ok=True)
    with (RESULTS / "join_candidates_v1.tsv").open("w", newline="") as f:
        w = csv.writer(f, delimiter="\t")
        w.writerow(["pair_id", "unit_a", "unit_b", "centre_distance", "names_a", "names_b"])
        for n, (a, d) in enumerate(sorted(pairs.items(), key=lambda kv: kv[1]), 1):
            w.writerow([f"P{n:05d}", a[0], a[1], f"{d:.4f}",
                        unit_line([(info[m][0], sp.get(m, 0)) for m in units[a[0]]]),
                        unit_line([(info[m][0], sp.get(m, 0)) for m in units[a[1]]])])
    print(f"units {len(units)}, candidate pairs {len(pairs)} (centre distance < {args.max_dist})")


def jobs(args) -> None:
    rows = list(csv.DictReader((RESULTS / "join_candidates_v1.tsv").open(), delimiter="\t"))
    if args.cache:
        known = known_answers(pickle.load(args.cache.open("rb"))["units"])
        before = len(rows)
        rows = [r for r in rows if frozenset((int(r["unit_a"]), int(r["unit_b"]))) not in known]
        print(f"{before - len(rows)} of {before} pairs have an earlier answer and get no job")
    random.Random(5).shuffle(rows)
    out = args.folder / "jobs"
    out.mkdir(parents=True, exist_ok=True)
    (args.folder / "out").mkdir(exist_ok=True)
    n, buf, ids = 0, [], []

    def flush():
        nonlocal n, buf, ids
        if not ids:
            return
        n += 1
        name = f"j{n:04d}"
        head = f"PAIRS: {' '.join(ids)}\nWrite one JSON line per pair, in this order, to out/{name}.out.jsonl\n\n"
        (out / f"{name}.txt").write_text(head + "".join(buf), encoding="utf-8")
        buf, ids = [], []

    for r in rows:
        block = f"<<<PAIR {r['pair_id']}>>>\nA: {r['names_a']}\nB: {r['names_b']}\n<<<END {r['pair_id']}>>>\n\n"
        if ids and sum(len(b.encode()) for b in buf) + len(block.encode()) > JOB_BYTES:
            flush()
        buf.append(block)
        ids.append(r["pair_id"])
    flush()
    print(f"{n} job files in {out}")


def approach_a(args) -> None:
    data = pickle.load(args.cache.open("rb"))
    units, pairs, neigh = data["units"], data["pairs"], data["neigh"]
    gold4, agree, total = read_gold([EVAL_DIR / "labels_A.tsv", EVAL_DIR / "labels_B.tsv"])
    pop = {i: len(v) for i, v in bin_pairs(neigh).items()}
    n_in = defaultdict(int)
    for *_, dist in gold4:
        n_in[int(dist / BIN)] += 1
    gold = [(a, b, s, pop[int(dist / BIN)] / n_in[int(dist / BIN)]) for a, b, s, dist in gold4]
    sizes = [len(u) for u in units]
    rows = []
    for t100 in [None] + list(range(6, 19)):
        t = None if t100 is None else t100 / 100
        chosen = [] if t is None else [p for p in pairs if p[2] < t]
        subjects = join_units(len(units), chosen, sizes)
        groups = [[m for i in s for m in units[i]] for s in subjects]
        multi = [g for g in groups if len(g) >= 2]
        sc = score(multi, gold)
        rows.append({"t": "none" if t is None else t, "joins": len(chosen), "subjects": len(subjects),
                     "names_in_multi": sum(map(len, multi)), "largest": max(map(len, groups)),
                     **{k: round(v, 3) for k, v in sc.items()}})
    with (RESULTS / "join_approach_a_v1.tsv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]), delimiter="\t")
        w.writeheader()
        w.writerows(rows)
    for r in rows:
        print(r)


def ingest(args) -> None:
    rows = {r["pair_id"]: r for r in csv.DictReader((RESULTS / "join_candidates_v1.tsv").open(), delimiter="\t")}
    got, bad = {}, []
    for p in sorted((args.folder / "out").glob("j*.out.jsonl")):
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                bad.append((p.name, line[:120]))
                continue
            pid, dec = obj.get("pair"), obj.get("decision")
            if pid in rows and dec in DECISIONS:
                got[pid] = (dec, obj.get("confidence", ""))
            else:
                bad.append((p.name, line[:120]))
    reused = 0
    if args.cache:
        known = known_answers(pickle.load(args.cache.open("rb"))["units"])
        for pid, r in rows.items():
            dec = known.get(frozenset((int(r["unit_a"]), int(r["unit_b"]))))
            if dec and pid not in got:
                got[pid] = (dec, REUSED)
                reused += 1
    with (RESULTS / "join_llm_v1.tsv").open("w", newline="") as f:
        w = csv.writer(f, delimiter="\t")
        w.writerow(["pair_id", "centre_distance", "decision", "confidence"])
        for pid, r in rows.items():
            if pid in got:
                w.writerow([pid, r["centre_distance"], *got[pid]])
    print(f"answers {len(got)} of {len(rows)} pairs ({reused} reused from an earlier run), bad lines {len(bad)}")


def weighted_pr(gold: list, predict) -> dict:
    """gold: (pair_id, distance, is_same, weight). predict(pair_id, distance) -> bool. Return precision, recall, joins share."""
    tp = fp = fn = 0.0
    for pid, dist, same, w in gold:
        hit = predict(pid, dist)
        tp += w * (hit and same)
        fp += w * (hit and not same)
        fn += w * (same and not hit)
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    return {"precision": round(p, 3), "recall": round(r, 3)}


def compare(args) -> None:
    ev = EVAL_DIR
    cand = {r["pair_id"]: float(r["centre_distance"]) for r in csv.DictReader((RESULTS / "join_candidates_v1.tsv").open(), delimiter="\t")}
    la = {r["pair_id"]: r["label"] for r in csv.DictReader((ev / "join_labels_A.tsv").open(), delimiter="\t")}
    lb = {r["pair_id"]: r["label"] for r in csv.DictReader((ev / "join_labels_B.tsv").open(), delimiter="\t")}
    agree = [p for p in la if la[p] == lb.get(p)]
    print(f"labelled {len(la)}, agree {len(agree)}, same {sum(la[p] == 'same' for p in agree)}")
    pop = defaultdict(int)
    for d in cand.values():
        pop[int(d / 0.02)] += 1
    n_in = defaultdict(int)
    for p in agree:
        n_in[int(cand[p] / 0.02)] += 1
    gold = [(p, cand[p], la[p] == "same", pop[int(cand[p] / 0.02)] / n_in[int(cand[p] / 0.02)]) for p in agree]
    for b in sorted(n_in):
        g = [x for x in gold if int(x[1] / 0.02) == b]
        print(f"band {b * 0.02:.2f}: gold {len(g)}, same {sum(x[2] for x in g)}, candidates {pop[b]}")
    for t100 in range(6, 19):
        t = t100 / 100
        print(f"A t={t:.2f}", weighted_pr(gold, lambda pid, d: d < t))
    llm_path = RESULTS / "join_llm_v1.tsv"
    if llm_path.exists():
        llm = {r["pair_id"]: r for r in csv.DictReader(llm_path.open(), delimiter="\t")}
        g = [x for x in gold if x[0] in llm]
        print(f"C answers for {len(g)} of {len(gold)} gold pairs")
        print("C same", weighted_pr(g, lambda pid, d: llm[pid]["decision"] == "same"))
        print("C same+high", weighted_pr(g, lambda pid, d: llm[pid]["decision"] == "same" and llm[pid]["confidence"] == "high"))
        for t100 in (12, 14, 16):
            print(f"C same and d<{t100 / 100}", weighted_pr(g, lambda pid, d: llm[pid]["decision"] == "same" and d < t100 / 100))


def write_jobs(folder: Path, blocks: list, item: str, max_bytes: int = JOB_BYTES) -> int:
    """blocks: list of (item_id, text). Write folder/jobs/jNNNN.txt with the ID list on line 1 and the output path on line 2."""
    out = folder / "jobs"
    out.mkdir(parents=True, exist_ok=True)
    (folder / "out").mkdir(exist_ok=True)
    n, buf, ids, size = 0, [], [], 0
    for iid, text in blocks + [(None, None)]:
        block = None if iid is None else f"<<<{item} {iid}>>>\n{text}\n<<<END {iid}>>>\n\n"
        if ids and (iid is None or size + len(block.encode()) > max_bytes):
            n += 1
            name = f"j{n:04d}"
            head = (f"{item}S: {' '.join(ids)}\nWrite one JSON line per {item.lower()}, in this order, to "
                    f"out/{name}.out.jsonl\n\n")
            (out / f"{name}.txt").write_text(head + "".join(buf), encoding="utf-8")
            buf, ids, size = [], [], 0
        if iid is not None:
            buf.append(block)
            ids.append(iid)
            size += len(block.encode())
    return n


def unit_key(unit) -> str:
    """A stable key for a unit: its entity name IDs, sorted and joined by spaces."""
    return " ".join(str(m) for m in sorted(unit))


def joins_to_pairs(units: list, rows: list) -> tuple[list, int]:
    """rows: dicts with name_ids_a, name_ids_b, centre_distance. Return (pairs of unit indexes, unmatched count).
    A row whose unit no longer exists (for example after a rebuild of the groups) is unmatched and skipped."""
    index = {unit_key(u): i for i, u in enumerate(units)}
    pairs, unmatched = [], 0
    for r in rows:
        a, b = index.get(r["name_ids_a"]), index.get(r["name_ids_b"])
        if a is None or b is None:
            unmatched += 1
        else:
            pairs.append((a, b, float(r["centre_distance"])))
    return pairs, unmatched


CANNOT = RESULTS.parent / "data" / "cannot_links_v1.tsv"
DIFFERENTS = RESULTS.parent / "data" / "join_differents_v1.tsv"
CHAIN_SAMES = RESULTS.parent / "data" / "chain_sames_v1.tsv"
CHAIN_COLUMNS = ["name_ids_a", "name_ids_b", "source", "confidence"]


def known_answers(units: list, joins: Path | None = None, cannot: Path | None = None,
                  differents: Path | None = None) -> dict:
    """Unit pairs that an earlier run answered: frozenset of two unit indexes -> decision.
    `same` comes from data/joins_v1.tsv. `different` comes from data/cannot_links_v1.tsv and
    data/join_differents_v1.tsv. A `different` answer wins over a `same` answer for the same pair.
    A row whose unit no longer exists is skipped."""
    out = {}
    for path, decision in ((cannot or CANNOT, "different"), (differents or DIFFERENTS, "different"),
                           (joins or JOINS, "same")):
        if not path.exists():
            continue
        rows = [dict(r, centre_distance="0") for r in csv.DictReader(path.open(), delimiter="\t")]
        for a, b, _ in joins_to_pairs(units, rows)[0]:
            out.setdefault(frozenset((a, b)), decision)
    return out


def chain_answered(units: list, cannot: Path | None = None, sames: Path | None = None) -> set:
    """Unit pairs that an earlier chain check answered: the cannot-links (different) and data/chain_sames_v1.tsv (same).
    chain-jobs asks none of them again. Missing files: an empty set."""
    out = set()
    for path in (cannot or CANNOT, sames or CHAIN_SAMES):
        if path.exists():
            rows = [dict(r, centre_distance="0") for r in csv.DictReader(path.open(), delimiter="\t")]
            out |= {frozenset((a, b)) for a, b, _ in joins_to_pairs(units, rows)[0]}
    return out


def cannot_links(units: list) -> set:
    """Unit pairs that an answer called different, from data/cannot_links_v1.tsv. Missing file: no constraints."""
    if not CANNOT.exists():
        return set()
    rows = [dict(r, centre_distance="0") for r in csv.DictReader(CANNOT.open(), delimiter="\t")]
    pairs, unmatched = joins_to_pairs(units, rows)
    if unmatched:
        print(f"warning: {unmatched} cannot-links point to a unit that no longer exists", file=sys.stderr)
    return {frozenset((a, b)) for a, b, _ in pairs}


def llm_same_pairs(units: list) -> list:
    rows = list(csv.DictReader(JOINS.open(), delimiter="\t"))
    pairs, unmatched = joins_to_pairs(units, rows)
    if unmatched:
        print(f"warning: {unmatched} of {len(rows)} joins point to a unit that no longer exists", file=sys.stderr)
    return pairs


JOIN_COLUMNS = ["name_ids_a", "name_ids_b", "centre_distance", "confidence"]


def merge_pair_rows(new_rows: list, old_rows: list) -> tuple[list, int]:
    """The new rows, then each old row whose pair of name ID sets is not in the new rows. It serves the joins and the
    cannot-links. An old row can belong to units of an earlier run, so a new run must not delete it.
    A new row with the confidence `reused` repeats a stored answer, so it takes the confidence of the stored row.
    Returns (rows, old rows kept)."""
    old = {frozenset((r["name_ids_a"], r["name_ids_b"])): r for r in old_rows}
    out = []
    for r in new_rows:
        stored = old.get(frozenset((r["name_ids_a"], r["name_ids_b"])))
        if r.get("confidence") == REUSED and stored and stored.get("confidence") not in (None, "", REUSED):
            r = dict(r, confidence=stored["confidence"])
        out.append(r)
    seen = {frozenset((r["name_ids_a"], r["name_ids_b"])) for r in new_rows}
    kept = [r for r in old_rows if frozenset((r["name_ids_a"], r["name_ids_b"])) not in seen]
    return out + kept, len(kept)


def answer_rows(units: list, cand: dict, answers: list, decision: str) -> list:
    """The answers with this decision, keyed by the entity name IDs of each unit.
    cand: pair_id -> row of join_candidates_v1.tsv. answers: rows of join_llm_v1.tsv."""
    out = []
    for r in answers:
        if r["decision"] != decision:
            continue
        c = cand[r["pair_id"]]
        out.append({"name_ids_a": unit_key(units[int(c["unit_a"])]), "name_ids_b": unit_key(units[int(c["unit_b"])]),
                    "centre_distance": c["centre_distance"], "confidence": r["confidence"]})
    return out


def write_pair_file(path: Path, new_rows: list) -> tuple[int, int]:
    """Merge new_rows with the rows of path (merge_pair_rows), and write path. Return (rows written, old rows kept)."""
    old_rows = list(csv.DictReader(path.open(), delimiter="\t")) if path.exists() else []
    rows, kept = merge_pair_rows(new_rows, old_rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=JOIN_COLUMNS, delimiter="\t", extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    return len(rows), kept


def export_joins(args) -> None:
    """Write the same answers to data/joins_v1.tsv and the different answers to data/join_differents_v1.tsv.
    A later run reads both files, so it asks no pair again that has an answer."""
    units = pickle.load(args.cache.open("rb"))["units"]
    cand = {r["pair_id"]: r for r in csv.DictReader((RESULTS / "join_candidates_v1.tsv").open(), delimiter="\t")}
    answers = list(csv.DictReader((RESULTS / "join_llm_v1.tsv").open(), delimiter="\t"))
    for decision, path in (("same", JOINS), ("different", DIFFERENTS)):
        new_rows = answer_rows(units, cand, answers, decision)
        n, kept = write_pair_file(path, new_rows)
        print(f"{decision}: {len(new_rows)} from the answers + {kept} older rows kept = {n} written to {path}")


def subjects(args) -> None:
    from db import get_engine
    from scripts.subject_groups import choose_parent, load_speeches
    data = pickle.load(args.cache.open("rb"))
    units, info = data["units"], data["info"]
    with get_engine().connect() as conn:
        speeches, debates = defaultdict(set), defaultdict(set)
        for nid, sid, did in load_speeches(conn):
            speeches[nid].add(sid)
            debates[nid].add(did)
    subs = join_units(len(units), llm_same_pairs(units), [len(u) for u in units], cannot=cannot_links(units))
    tag_of = {m: info[m][2] for u in units for m in u}
    rows = []
    for s in subs:
        members = sorted((m for i in s for m in units[i]), key=lambda m: (-len(speeches[m]), info[m][0]))
        parent, share, others = choose_parent(members, tag_of, speeches)
        rows.append({"units": "+".join(str(i) for i in sorted(s)), "n_units": len(s), "n_names": len(members),
                     "n_speeches": len(set().union(*(speeches[m] for m in members))),
                     "n_debates": len(set().union(*(debates[m] for m in members))),
                     "label_auto": info[members[0]][0], "parent_tag": parent or "", "parent_share": round(share, 3),
                     "other_tags": "; ".join(others),
                     "names": " | ".join(f"{info[m][0]} ({len(speeches[m])})" for m in members),
                     "name_ids": " ".join(str(m) for m in members)})
    rows.sort(key=lambda r: (-r["n_speeches"], r["label_auto"]))
    for n, r in enumerate(rows, 1):
        r["subject_id"] = f"S{n:05d}"
    cols = ["subject_id", "label_auto", "n_units", "n_names", "n_speeches", "n_debates", "parent_tag",
            "parent_share", "other_tags", "units", "names", "name_ids"]
    with (RESULTS / "subjects_v1.tsv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, delimiter="\t")
        w.writeheader()
        w.writerows(rows)
    print(f"subjects {len(rows)}, with 2+ names {sum(r['n_names'] >= 2 for r in rows)}, joined {sum(r['n_units'] > 1 for r in rows)}")


LABEL_SUBJECTS = RESULTS / "label_subjects_v1.tsv"


def read_labels() -> dict:
    """The stored labels: name key -> (label, source). Missing file: no labels."""
    if not LABELS.exists():
        return {}
    return {r["name_ids"]: (r["label"], r["source"]) for r in csv.DictReader(LABELS.open(), delimiter="\t")}


def label_jobs(args) -> None:
    """A subject whose exact set of names has a stored label gets no job. The subject IDs of the jobs go to
    results/label_subjects_v1.tsv, so that labels-ingest reads them even after a later rebuild of the subjects."""
    known = read_labels()
    rows = [r for r in csv.DictReader((RESULTS / "subjects_v1.tsv").open(), delimiter="\t") if int(r["n_names"]) >= 2]
    before = len(rows)
    rows = [r for r in rows if name_key(r["name_ids"]) not in known]
    print(f"{before - len(rows)} of {before} subjects have a stored label and get no job")
    with LABEL_SUBJECTS.open("w", newline="") as f:
        w = csv.writer(f, delimiter="\t")
        w.writerow(["subject_id", "name_ids"])
        w.writerows((r["subject_id"], name_key(r["name_ids"])) for r in rows)
    random.Random(9).shuffle(rows)
    blocks = []
    for r in rows:
        names = r["names"].split(" | ")
        shown = "; ".join(names[:15]) + (f"; (+{len(names) - 15} more names)" if len(names) > 15 else "")
        blocks.append((r["subject_id"], f"Names: {shown}"))
    print(f"{write_jobs(args.folder, blocks, 'SUBJECT', 12000)} job files for {len(blocks)} subjects")


def chain_jobs(args) -> None:
    data = pickle.load(args.cache.open("rb"))
    units, info, sp = data["units"], data["info"], data["sp"]
    judged = {(int(r["unit_a"]), int(r["unit_b"])) for r in csv.DictReader((RESULTS / "join_candidates_v1.tsv").open(), delimiter="\t")}
    subs = join_units(len(units), llm_same_pairs(units), [len(u) for u in units])
    answered = chain_answered(units)
    rows, blocks, skipped = [], [], 0
    for s in subs:
        if len(s) < 3:
            continue
        s = sorted(s)
        for x in range(len(s)):
            for y in range(x + 1, len(s)):
                a, b = s[x], s[y]
                if frozenset((a, b)) in answered:
                    skipped += 1
                    continue
                if (a, b) in judged:
                    continue
                pid = f"C{len(rows) + 1:05d}"
                rows.append((pid, a, b))
                blocks.append((pid, "A: " + unit_line([(info[m][0], sp.get(m, 0)) for m in units[a]]) +
                               "\nB: " + unit_line([(info[m][0], sp.get(m, 0)) for m in units[b]])))
    with (RESULTS / "chain_pairs_v1.tsv").open("w", newline="") as f:
        w = csv.writer(f, delimiter="\t")
        w.writerow(["pair_id", "unit_a", "unit_b"])
        w.writerows(rows)
    rng = random.Random(13)
    rng.shuffle(blocks)
    print(f"{skipped} chain pairs have an earlier chain answer and get no job")
    print(f"{write_jobs(args.folder, blocks, 'PAIR', 12000)} job files for {len(blocks)} chain pairs")


def read_answers(folder: Path, key: str = "pair") -> dict:
    """Read folder/out/j*.out.jsonl. Return {id: (decision, confidence)} for valid lines."""
    got = {}
    for p in sorted((folder / "out").glob("j*.out.jsonl")):
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if obj.get("decision") in DECISIONS:
                got[obj.get(key)] = (obj["decision"], obj.get("confidence", ""))
    return got


def chain_ingest(args) -> None:
    data = pickle.load(args.cache.open("rb"))
    units = data["units"]
    subs = join_units(len(units), llm_same_pairs(units), [len(u) for u in units])
    where = {u: i for i, s in enumerate(subs) for u in s}
    rows = []
    cand = {r["pair_id"]: r for r in csv.DictReader((RESULTS / "join_candidates_v1.tsv").open(), delimiter="\t")}
    for r in csv.DictReader((RESULTS / "join_llm_v1.tsv").open(), delimiter="\t"):
        a, b = int(cand[r["pair_id"]]["unit_a"]), int(cand[r["pair_id"]]["unit_b"])
        if r["decision"] == "different" and where[a] == where[b]:
            rows.append((unit_key(units[a]), unit_key(units[b]), "join", r["confidence"]))
    answers = read_answers(args.folder)
    pairs = list(csv.DictReader((RESULTS / "chain_pairs_v1.tsv").open(), delimiter="\t"))
    sames = []
    for r in pairs:
        dec = answers.get(r["pair_id"])
        if dec is None:
            continue
        row = (unit_key(units[int(r["unit_a"])]), unit_key(units[int(r["unit_b"])]), "chain", dec[1])
        (rows if dec[0] == "different" else sames).append(row)
    n_same = len(sames)
    cols = CHAIN_COLUMNS
    old_sames = list(csv.DictReader(CHAIN_SAMES.open(), delimiter="\t")) if CHAIN_SAMES.exists() else []
    merged_sames, _ = merge_pair_rows([dict(zip(cols, r)) for r in sames], old_sames)
    with CHAIN_SAMES.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, delimiter="\t", extrasaction="ignore")
        w.writeheader()
        w.writerows(merged_sames)
    new_rows = [dict(zip(cols, r)) for r in rows]
    old_rows = list(csv.DictReader(CANNOT.open(), delimiter="\t")) if CANNOT.exists() else []
    merged, kept = merge_pair_rows(new_rows, old_rows)
    with CANNOT.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, delimiter="\t", extrasaction="ignore")
        w.writeheader()
        w.writerows(merged)
    print(f"chain answers {len(answers)} of {len(pairs)} (same {n_same}); new cannot-links {len(rows)} "
          f"(join run {sum(r[2] == 'join' for r in rows)}, chain run {sum(r[2] == 'chain' for r in rows)}) "
          f"+ {kept} older kept = {len(merged)} written to {CANNOT}")


LABELS = RESULTS.parent / "data" / "subject_labels_v1.tsv"


def name_key(name_ids: str) -> str:
    return " ".join(sorted(name_ids.split(), key=int))


def merge_labels(new: dict, old: dict) -> tuple[dict, int]:
    """The new labels, and each old label whose name key has no new label. Returns (labels, old labels kept)."""
    kept = {k: v for k, v in old.items() if k not in new}
    return {**kept, **new}, len(kept)


def labels_ingest(args) -> None:
    before = {r["subject_id"]: r["name_ids"] for r in csv.DictReader(LABEL_SUBJECTS.open(), delimiter="\t")}
    after = {r["subject_id"]: name_key(r["name_ids"])
             for r in csv.DictReader((RESULTS / "subjects_v1.tsv").open(), delimiter="\t")}
    rows = {}
    for p in sorted((args.folder / "out").glob("j*.out.jsonl")):
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            sid, label = obj.get("subject"), (obj.get("label") or "").strip()
            if sid in before and label:
                rows[before[sid]] = (label, "llm")
    n_llm = len(rows)
    if args.relabels:
        for r in csv.DictReader(args.relabels.open(), delimiter="\t"):
            if r["subject_id"] in after and r["label"].strip():
                rows[after[r["subject_id"]]] = (r["label"].strip(), "llm_relabel")
    n_new = len(rows)
    rows, kept = merge_labels(rows, read_labels())
    with LABELS.open("w", newline="") as f:
        w = csv.writer(f, delimiter="\t")
        w.writerow(["name_ids", "label", "source"])
        for k, (label, src) in sorted(rows.items()):
            w.writerow([k, label, src])
    print(f"labels {len(rows)}: label run {n_llm}, relabels {n_new - n_llm}, older labels kept {kept}")


def choose_final_label(key: str, n_names: int, label_auto: str, labels: dict) -> tuple[str, str]:
    """An LLM label when one exists for this exact set of names. A single name is its own label. Else the most common name."""
    if key in labels:
        return labels[key]
    return (label_auto, "name") if n_names == 1 else (label_auto, "auto")


def final(args) -> None:
    from db import get_engine
    from scripts.subject_groups import load_speeches
    labels = read_labels()
    with get_engine().connect() as conn:
        speeches = defaultdict(set)
        for nid, sid, _ in load_speeches(conn):
            speeches[nid].add(sid)
    cols = ["subject_id", "label", "label_source", "parent_tag", "parent_share", "n_names", "n_speeches", "n_debates",
            "names", "speech_ids"]
    counts = defaultdict(int)
    with (RESULTS / "subjects_final_v1.tsv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, delimiter="\t")
        w.writeheader()
        for r in csv.DictReader((RESULTS / "subjects_v1.tsv").open(), delimiter="\t"):
            label, src = choose_final_label(name_key(r["name_ids"]), int(r["n_names"]), r["label_auto"], labels)
            counts[src] += 1
            sp = sorted(set().union(*(speeches[int(m)] for m in r["name_ids"].split())))
            w.writerow({"subject_id": r["subject_id"], "label": label, "label_source": src, "parent_tag": r["parent_tag"],
                        "parent_share": r["parent_share"], "n_names": r["n_names"], "n_speeches": r["n_speeches"],
                        "n_debates": r["n_debates"], "names": r["names"], "speech_ids": " ".join(map(str, sp))})
    print("subjects by label source:", dict(counts))


# ---------- recheck: ask a model again about stored answers ----------

RUNS = RESULTS.parent / "runs"
LIMITS = (0.5, 0.6, 0.65, 0.7, 0.75, 0.8, 0.85, 0.9)
PAIR_COLUMNS = ["pair_id", "source", "name_ids_a", "name_ids_b", "stored_decision", "stored_confidence",
                "names_a", "names_b"]


def stored_sample(rows: dict[str, list[dict]], n: int, seed: int = 17, exclude: set | None = None) -> list[dict]:
    """rows: decision -> stored rows. Draw n rows, half of each decision. A row with a confidence that is not
    `high` or `low` (for example `reused`) is not drawn, because its stored answer is not known in full.
    exclude: pairs of name ID keys, as frozensets, that are not drawn, for example the pairs of an earlier run."""
    from scripts.subject_pair_ask import CONFIDENCES
    rng = random.Random(seed)
    exclude = exclude or set()
    out = []
    for i, decision in enumerate(DECISIONS):
        pool = [r for r in rows.get(decision, []) if r.get("confidence") in CONFIDENCES
                and frozenset((r.get("name_ids_a"), r.get("name_ids_b"))) not in exclude]
        take = n // 2 + (n % 2 if i == 0 else 0)
        out += [dict(r, stored_decision=decision) for r in rng.sample(pool, min(take, len(pool)))]
    return out


def name_lines(conn, keys: set[str]) -> dict[str, str]:
    """Unit key (entity name IDs joined by spaces) -> the name line of the unit, as the join step shows it.
    A unit with a name ID that the database no longer holds gets no line."""
    from sqlalchemy import text
    ids = sorted({int(x) for k in keys for x in k.split()})
    rows = conn.execute(text("""
        SELECT e.id, e.name, count(DISTINCT s.speech_id)
        FROM entity_names e
        LEFT JOIN speech_items s ON s.entity_name_id = e.id AND s.kept AND s.source IN ('llm', 'dictionary')
        WHERE e.id = ANY(:ids) GROUP BY e.id, e.name"""), {"ids": ids}).fetchall()
    found = {r[0]: (r[1], r[2]) for r in rows}
    out = {}
    for k in keys:
        members = [int(x) for x in k.split()]
        if all(m in found for m in members):
            out[k] = unit_line(sorted((found[m] for m in members), key=lambda x: (-x[1], x[0])))
    return out


def agreement(pairs: list[dict], answers: dict[str, dict]) -> tuple[dict, list[dict]]:
    """Compare the stored decision of each pair with the new answer. Return the counts for each stored decision and
    confidence, as (pairs with a new answer, equal answers), and the pairs with a different answer."""
    counts, differ = {}, []
    for p in pairs:
        a = answers.get(p["pair_id"])
        if a is None:
            continue
        key = (p["stored_decision"], p["stored_confidence"])
        n, eq = counts.get(key, (0, 0))
        same = a["decision"] == p["stored_decision"]
        counts[key] = (n + 1, eq + same)
        if not same:
            differ.append(dict(p, new=a))
    return counts, differ


def limit_table(pairs: list[dict], answers: dict[str, dict], limits: tuple = LIMITS) -> list[tuple]:
    """For each limit: (limit, equal answers, stored `same` kept, stored `different` kept, pairs with an answer).
    The answer is `same` when its probability of `same` is at least the limit. Answers with no probability are skipped."""
    asked = [(p, answers[p["pair_id"]]["p_same"]) for p in pairs
             if "p_same" in answers.get(p["pair_id"], {})]
    out = []
    for t in limits:
        same = sum(1 for p, ps in asked if p["stored_decision"] == "same" and ps >= t)
        diff = sum(1 for p, ps in asked if p["stored_decision"] == "different" and ps < t)
        out.append((t, same + diff, same, diff, len(asked)))
    return out


def answer_file_name(judge: str, thinking: str | None = None) -> str:
    """The answer file of a judge in a run folder. Each thinking level of the LLM gets its own file."""
    if thinking and judge != "llm":
        raise SystemExit("--thinking applies only to --judge llm")
    return f"answers_{judge}{'-' + thinking if thinking else ''}.jsonl"


def recheck(args) -> None:
    from scripts.subject_pair_ask import BATCH_PAIRS, DEFAULT_LLM, JOIN_PROMPT, PROMPTS, ask_pairs, read_done
    run = RUNS / args.run
    pairs_path = run / "pairs.tsv"
    if not pairs_path.exists():
        if not args.sample:
            raise SystemExit(f"{pairs_path} does not exist. Give --sample N to draw the pairs.")
        from db import get_engine
        stored = {"same": list(csv.DictReader(JOINS.open(), delimiter="\t")),
                  "different": list(csv.DictReader(DIFFERENTS.open(), delimiter="\t"))}
        exclude = set()
        for other in args.exclude or []:
            exclude |= {frozenset((r["name_ids_a"], r["name_ids_b"]))
                        for r in csv.DictReader((RUNS / other / "pairs.tsv").open(), delimiter="\t")}
        drawn = stored_sample(stored, args.sample * 2, args.seed, exclude)
        with get_engine().connect() as conn:
            lines = name_lines(conn, {r[k] for r in drawn for k in ("name_ids_a", "name_ids_b")})
        drawn = [r for r in drawn if r["name_ids_a"] in lines and r["name_ids_b"] in lines]
        keep = []
        for decision in DECISIONS:
            want = (args.sample + 1) // 2 if decision == DECISIONS[0] else args.sample // 2
            keep += [r for r in drawn if r["stored_decision"] == decision][:want]
        run.mkdir(parents=True, exist_ok=True)
        with pairs_path.open("w", newline="") as f:
            w = csv.writer(f, delimiter="\t")
            w.writerow(PAIR_COLUMNS)
            for i, r in enumerate(keep, 1):
                w.writerow([f"R{i:04d}", "joins_v1" if r["stored_decision"] == "same" else "join_differents_v1",
                            r["name_ids_a"], r["name_ids_b"], r["stored_decision"], r["confidence"],
                            lines[r["name_ids_a"]], lines[r["name_ids_b"]]])
        print(f"drew {len(keep)} stored pairs -> {pairs_path}")
    pairs = list(csv.DictReader(pairs_path.open(), delimiter="\t"))
    out = run / answer_file_name(args.judge, args.thinking)
    todo = [p for p in pairs if p["pair_id"] not in read_done(out)]
    chars = sum(len(p["names_a"]) + len(p["names_b"]) for p in todo)
    prompt_chars = len((PROMPTS / JOIN_PROMPT).read_text(encoding="utf-8"))
    calls = -(-len(todo) // BATCH_PAIRS) if args.judge == "llm" else len(todo)
    print(f"recheck: {len(pairs)} pairs, {len(todo)} with no {args.judge} answer, {calls} calls, about "
          f"{(chars + calls * prompt_chars) // 4:,} input tokens")
    if not args.dry_run and todo:
        from decision_model import MODEL
        model = args.model or (DEFAULT_LLM if args.judge == "llm" else MODEL)
        ask_pairs([(p["pair_id"], p["names_a"], p["names_b"]) for p in todo], out, args.judge, model,
                  workers=args.workers, tries=args.tries, thinking=args.thinking)
    for path in sorted(run.glob("answers_*.jsonl")):
        counts, differ = agreement(pairs, read_done(path))
        n, eq = sum(c[0] for c in counts.values()), sum(c[1] for c in counts.values())
        print(f"\n{path.name}: {eq} of {n} answers equal the stored answer")
        table = limit_table(pairs, read_done(path))
        if table and table[0][4]:
            print("  limit  equal  stored same kept  stored different kept")
            for t, eq_t, s, d, n_t in table:
                print(f"  {t:5}  {eq_t:3} of {n_t}  {s:5}  {d:5}")
        for key in sorted(counts):
            print(f"  stored {key[0]:9} {key[1]:4}: {counts[key][1]} of {counts[key][0]} equal")
        for d in differ:
            new = d["new"]
            extra = f"p_same {new['p_same']}" if "p_same" in new else new.get("confidence", "")
            print(f"  {d['pair_id']} stored {d['stored_decision']} ({d['stored_confidence']}), "
                  f"new {new['decision']} ({extra})\n      A: {d['names_a'][:160]}\n      B: {d['names_b'][:160]}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["candidates", "jobs", "approach-a", "ingest", "export-joins", "chain-ingest", "labels-ingest", "final", "compare", "subjects", "label-jobs", "chain-jobs", "recheck"])
    ap.add_argument("--cache", type=Path)
    ap.add_argument("--folder", type=Path)
    ap.add_argument("--max-dist", type=float, default=MAX_DIST)
    ap.add_argument("--relabels", type=Path)
    ap.add_argument("--run", help="recheck: the name of the run folder in runs/")
    ap.add_argument("--sample", type=int, help="recheck: the count of stored pairs to draw, at the first call")
    ap.add_argument("--judge", choices=("llm", "decision"), default="llm", help="recheck: the model that answers")
    ap.add_argument("--model", help="recheck: the model name (default: the default of the judge)")
    ap.add_argument("--workers", type=int, default=4, help="recheck: calls at the same time (default 4)")
    ap.add_argument("--tries", type=int, default=3, help="recheck: calls for one request before it fails (default 3)")
    ap.add_argument("--dry-run", action="store_true", help="recheck: print the counts, call no model")
    ap.add_argument("--thinking", choices=("low", "medium", "high"),
                    help="recheck --judge llm: the thinking level (default: the default of the model). "
                         "Each level writes its own answer file")
    ap.add_argument("--seed", type=int, default=17, help="recheck: the seed of the random sample (default 17)")
    ap.add_argument("--exclude", nargs="+", help="recheck: do not draw the pairs of these earlier runs")
    args = ap.parse_args()
    if args.command == "recheck" and not (args.run and re.fullmatch(r"[A-Za-z0-9_.-]+", args.run)):
        raise SystemExit("recheck needs --run with letters, digits, and the marks _ . - only")
    {"candidates": build, "jobs": jobs, "approach-a": approach_a, "ingest": ingest, "export-joins": export_joins, "chain-ingest": chain_ingest, "labels-ingest": labels_ingest, "final": final, "compare": compare,
     "subjects": subjects, "label-jobs": label_jobs, "chain-jobs": chain_jobs, "recheck": recheck}[args.command](args)


if __name__ == "__main__":
    main()

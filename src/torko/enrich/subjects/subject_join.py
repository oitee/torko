"""Join small subject groups that are one specific subject (step 2 after src/torko/enrich/subjects/subject_groups.py).

A unit is a group of 2 or more names from subject_groups.py, or a single name with 2 or more speeches.
The centre of a unit is the normalised mean of its name vectors.
Candidate pairs: for each unit, its 5 nearest units by centre, when the cosine distance is below --max-dist.

The answers of the join step and the chain step are in the table subject_pair_answers (db/init/12-subject-answers.sql,
src/torko/enrich/subjects/subject_answers.py). Each answer is keyed by the entity name IDs of the two units, so a later run of
`candidates` keeps the answers. When two answers of one pair disagree, `different` wins. The labels of the subjects are
in the table subject_labels (db/init/13-subject-labels.sql). The newest label of a set of names wins.

Subcommands:
  candidates  Build the units and the candidate pairs. Write results/join_candidates_v1.tsv and a cache file.
  ask         Ask the LLM about each candidate pair with no stored answer (prompt prompts/join_v1.md), check each
              answer, and store the answers in subject_pair_answers. --run NAME keeps the raw answers in
              runs/NAME/answers_join.jsonl, which git ignores, so a stopped run continues with the same command.
              --dry-run prints the counts and calls no model. --sample N asks only N pairs. The run stops before it
              asks more than --max-pairs pairs.
  approach-a  Join the units of every pair with a centre distance below t, for several t. Score each t
              with the labelled name pairs of tags/subject_groups/eval/.
  subjects    Join the units of every `same` answer of the join step, but never across a pair with a `different`
              answer. Write results/subjects_v1.tsv with one row per subject. The column unit_keys holds the
              name IDs of each unit, so src/torko/enrich/subjects/load_subjects.py can save the units in the table subject_units.
  ask-labels  Ask the LLM for a short label of each subject of results/subjects_v1.tsv with 2 or more names and no
              stored label for its exact set of names (prompt prompts/label_v2.md), check each label, and store
              the labels in the table subject_labels. The same options as `ask`. Run it after `subjects`.
  ask-chains  The chain guard. The `same` joins can connect units in a chain: A joins B, and B joins C. Ask the LLM
              about each pair inside a chain of 3 or more units that no answer judged directly (prompt
              prompts/chain_v2.md), and store the answers with the question `chain`. A `different` answer blocks the
              join in `subjects`. The same options as `ask`. Run it after `ask`.
  final       Write results/subjects_final_v1.tsv: one row per subject with its label, parent tag, names, and speech IDs.
              The label is the newest stored label of the exact set of names, else the name with the most speeches.
  compare     Score approach A (each limit t) and approach C on the labelled candidate pairs of
              tags/subject_groups/eval/ (join_labels_A.tsv, join_labels_B.tsv). Gold = pairs where both labels agree.
              Each gold pair counts for the candidate pairs of its distance band of 0.02.
  recheck-labels  Ask the LLM again for the label of a sample of subjects with a stored label (prompt
              prompts/label_v2.md), and print the old and the new label side by side, for a person to read.
              --run NAME, --sample N (at the first call), --seed, --dry-run.
  recheck     Ask a model again about a sample of stored answers (--question join or chain), and compare. --run NAME names the run folder
              runs/NAME/. The first call draws the sample (--sample N, half `same` and half `different`) into
              runs/NAME/pairs.tsv. Each later call asks the same pairs. --judge llm or --judge decision chooses the
              model. --dry-run prints the counts and calls no model. The command never changes a stored answer.
`ask`, `ask-chains`, `ask-labels`, `recheck`, and `recheck-labels` call a model. Only `ask`, `ask-chains`, and
`ask-labels` write to the database.

    source .venv/bin/activate && set -a && source .env && set +a
    python -m torko.enrich.subjects.subject_join candidates --cache /tmp/units.pkl
    python -m torko.enrich.subjects.subject_join ask --cache /tmp/units.pkl --run 2026-12 --dry-run
    python -m torko.enrich.subjects.subject_join ask --cache /tmp/units.pkl --run 2026-12 --sample 50
    python -m torko.enrich.subjects.subject_join ask-chains --cache /tmp/units.pkl --run 2026-12 --dry-run
    python -m torko.enrich.subjects.subject_join subjects --cache /tmp/units.pkl
    python -m torko.enrich.subjects.subject_join ask-labels --run 2026-12 --dry-run
    python -m torko.enrich.subjects.subject_join recheck --run recheck_2026-11-17 --sample 50 --judge llm --dry-run
"""
from __future__ import annotations

from torko.paths import REPO
import argparse
import csv
import json
import pickle
import random
import re
import sys
from collections import defaultdict
from pathlib import Path


from torko.enrich.subjects.subject_answers import ordered
from torko.enrich.subjects.subject_groups import EXCLUDED_TYPES, find, group_with_guard, knn, load_names, load_vectors
from torko.enrich.subjects.subject_groups_eval import BIN, EVAL_DIR, bin_pairs, edges_for, read_gold, score

RESULTS = REPO / "tags" / "subject_groups" / "results"
D_GROUP, MAX_GROUP = 0.10, 15
N_NEAR = 5
MAX_DIST = 0.18
MAX_JOINED = 40
SHOW_NAMES = 12
JOB_BYTES = 14000
DECISIONS = ("same", "different")


def unit_line(names: list, show: int = SHOW_NAMES) -> str:
    """names: list of (name, speeches), most speeches first. Show at most `show` names."""
    shown = "; ".join(f"{n} ({s})" for n, s in names[:show])
    more = len(names) - show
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
    from torko.db.engine import get_engine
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


def stored_rows() -> list[dict]:
    """The rows of the table subject_pair_answers: the join and chain answers."""
    from torko.db.engine import get_engine
    from torko.enrich.subjects.subject_answers import read_rows
    with get_engine().connect() as conn:
        return read_rows(conn)


def unit_pairs(units: list, rows: list[dict], label: str = "") -> list[tuple]:
    """(unit index a, unit index b, row) for each row whose two groups are units of this run. A row whose group no
    longer exists (for example after a rebuild of the groups) is skipped. With a label, the count is printed."""
    index = {unit_key(u): i for i, u in enumerate(units)}
    out, unmatched = [], 0
    for r in rows:
        a, b = index.get(r["name_ids_a"]), index.get(r["name_ids_b"])
        if a is None or b is None:
            unmatched += 1
        else:
            out.append((a, b, r))
    if label and unmatched:
        print(f"note: {unmatched} of {len(rows)} {label} point to a group that is not a unit of this run", file=sys.stderr)
    return out


def known_answers(units: list, rows: list[dict]) -> dict:
    """Unit pairs with a stored answer: frozenset of two unit indexes -> decision. `different` wins over `same`."""
    from torko.enrich.subjects.subject_answers import decisions
    by_key = decisions(rows)
    index = {unit_key(u): i for i, u in enumerate(units)}
    out = {}
    for pair, decision in by_key.items():
        a, b = (index.get(k) for k in pair)
        if a is not None and b is not None:
            out[frozenset((a, b))] = decision
    return out


def chain_answered(units: list, rows: list[dict]) -> set:
    """Unit pairs that need no chain answer: each pair with a chain answer, and each pair with a `different` answer."""
    return {frozenset((a, b)) for a, b, r in unit_pairs(units, rows)
            if r["question"] == "chain" or r["decision"] == "different"}


def cannot_links(units: list, rows: list[dict]) -> set:
    """Unit pairs that an answer called different. `subjects` never joins across such a pair."""
    return {frozenset((a, b)) for a, b, r in unit_pairs(units, [r for r in rows if r["decision"] == "different"],
                                                        "different answers")}


def llm_same_pairs(units: list, rows: list[dict]) -> list:
    """(unit a, unit b, centre distance) for each `same` answer of the join step."""
    joins = [r for r in rows if r["question"] == "join" and r["decision"] == "same"]
    return [(a, b, float(r["centre_distance"] or 0.0)) for a, b, r in unit_pairs(units, joins, "joins")]


def subjects(args) -> None:
    from torko.db.engine import get_engine
    from torko.enrich.subjects.subject_groups import choose_parent, load_speeches
    data = pickle.load(args.cache.open("rb"))
    units, info = data["units"], data["info"]
    with get_engine().connect() as conn:
        speeches, debates = defaultdict(set), defaultdict(set)
        for nid, sid, did in load_speeches(conn):
            speeches[nid].add(sid)
            debates[nid].add(did)
    stored = stored_rows()
    subs = join_units(len(units), llm_same_pairs(units, stored), [len(u) for u in units],
                      cannot=cannot_links(units, stored))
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
                     "name_ids": " ".join(str(m) for m in members),
                     "unit_keys": " | ".join(unit_key(units[i]) for i in sorted(s))})
    rows.sort(key=lambda r: (-r["n_speeches"], r["label_auto"]))
    for n, r in enumerate(rows, 1):
        r["subject_id"] = f"S{n:05d}"
    cols = ["subject_id", "label_auto", "n_units", "n_names", "n_speeches", "n_debates", "parent_tag",
            "parent_share", "other_tags", "units", "names", "name_ids", "unit_keys"]
    with (RESULTS / "subjects_v1.tsv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, delimiter="\t")
        w.writeheader()
        w.writerows(rows)
    print(f"subjects {len(rows)}, with 2+ names {sum(r['n_names'] >= 2 for r in rows)}, joined {sum(r['n_units'] > 1 for r in rows)}")


def read_labels() -> dict:
    """The stored labels: subject key -> (label, source) of the newest row of the table subject_labels."""
    from torko.db.engine import get_engine
    from torko.enrich.subjects.subject_answers import latest_labels, read_label_rows
    with get_engine().connect() as conn:
        return latest_labels(read_label_rows(conn))


def name_key(name_ids: str) -> str:
    return " ".join(sorted(name_ids.split(), key=int))


def label_todo(subject_rows: list[dict], labels: dict, show: int = 15) -> list[tuple[str, str, str]]:
    """(ID, name line, subject key) for each subject of results/subjects_v1.tsv with 2 or more names and no stored
    label for its exact set of names. The ID is S and the smallest name ID of the subject: a name is in one subject
    only, so the ID stays the same when the subjects are built again."""
    out = []
    for r in subject_rows:
        if int(r["n_names"]) < 2:
            continue
        key = name_key(r["name_ids"])
        if key in labels:
            continue
        names = r["names"].split(" | ")
        shown = "; ".join(names[:show]) + (f"; (+{len(names) - show} more names)" if len(names) > show else "")
        out.append((f"S{key.split()[0]}", shown, key))
    return out


def ask_labels(args) -> None:
    """Ask the LLM for the label of each subject with 2 or more names and no stored label, and store the labels."""
    from torko.enrich.subjects.subject_label_ask import BATCH_SUBJECTS, LABEL_PROMPT, ask_labels as ask_llm_labels
    from torko.enrich.subjects.subject_pair_ask import DEFAULT_LLM, PROMPTS, read_done
    rows = list(csv.DictReader((RESULTS / "subjects_v1.tsv").open(), delimiter="\t"))
    todo = label_todo(rows, read_labels())
    print(f"ask-labels: {len(rows)} subjects, {sum(int(r['n_names']) >= 2 for r in rows)} with 2 or more names, "
          f"{len(todo)} with no stored label")
    if args.sample:
        todo = todo[:args.sample]
    out = RUNS / args.run / "answers_labels.jsonl"
    asked = read_done(out, "subject")
    left = [s for s in todo if asked.get(s[0], {}).get("subject_key") != s[2]]
    calls = -(-len(left) // BATCH_SUBJECTS)
    chars = sum(len(s[1]) for s in left) + calls * len((PROMPTS / LABEL_PROMPT).read_text(encoding="utf-8"))
    print(f"{len(left)} subjects not asked in this run, prompt {LABEL_PROMPT}, {calls} calls, about "
          f"{chars // 4:,} input tokens")
    if args.dry_run:
        return
    if len(left) > args.max_pairs:
        raise SystemExit(f"{len(left)} subjects is more than --max-pairs {args.max_pairs}. Check the cost, then run "
                         f"again with a higher --max-pairs, or with --sample N.")
    model = args.model or DEFAULT_LLM
    failed = ask_llm_labels(left, out, model, args.workers, args.tries, args.thinking) if left else 0
    store_labels([s[2] for s in todo], read_done(out, "subject"), model)
    if failed:
        sys.exit(1)


def store_labels(keys: list[str], answers: dict, model: str) -> None:
    """Store each answer whose subject key is one of `keys`: the subjects that still need a label."""
    from torko.db.engine import get_engine
    from torko.llm.client import model_id
    from torko.enrich.subjects.subject_answers import add_labels
    from torko.enrich.subjects.subject_label_ask import LABEL_PROMPT
    wanted = set(keys)
    rows = [{"subject_key": a["subject_key"], "label": a["label"], "source": "llm"}
            for a in answers.values() if a.get("subject_key") in wanted]
    with get_engine().begin() as conn:
        added = add_labels(conn, rows, LABEL_PROMPT.rsplit(".", 1)[0], model_id(conn, model))
    print(f"stored: {added} new rows in subject_labels, from {len(rows)} labels of this run")


def choose_final_label(key: str, n_names: int, label_auto: str, labels: dict) -> tuple[str, str]:
    """An LLM label when one exists for this exact set of names. A single name is its own label. Else the most common name."""
    if key in labels:
        return labels[key]
    return (label_auto, "name") if n_names == 1 else (label_auto, "auto")


def final(args) -> None:
    from torko.db.engine import get_engine
    from torko.enrich.subjects.subject_groups import load_speeches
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


# ---------- ask: the join answers of new candidate pairs ----------

MAX_PAIRS = 1000   # ask: the most pairs of one run with no --max-pairs. About $0.70 with the LLM on 17 November 2026.


def pending_pairs(cand: list[dict], known: dict) -> list[dict]:
    """The candidate pairs with no stored answer, in a fixed random order (so that --sample N is the same N pairs)."""
    todo = [r for r in cand if frozenset((int(r["unit_a"]), int(r["unit_b"]))) not in known]
    random.Random(5).shuffle(todo)
    return todo


def answer_table_rows(units: list, cand: dict[str, dict], answers: dict[str, dict], question: str = "join") -> list[dict]:
    """The rows for the table subject_pair_answers from the LLM answers.
    cand: pair_id -> dict with unit_a, unit_b, and centre_distance (empty for a chain pair). answers: pair_id -> line."""
    rows = []
    for pid, a in answers.items():
        c = cand.get(pid)
        if c is None:
            continue
        x, y = ordered(unit_key(units[int(c["unit_a"])]), unit_key(units[int(c["unit_b"])]))
        dist = c.get("centre_distance")
        rows.append({"name_ids_a": x, "name_ids_b": y, "question": question, "decision": a["decision"],
                     "confidence": a.get("confidence"), "centre_distance": float(dist) if dist else None})
    return rows


def chain_pairs(units: list, info: dict, sp: dict, judged: set, rows: list[dict]) -> list[dict]:
    """The pairs of units inside each chain of 3 or more units that the `same` joins make, when no answer judged the
    pair: no stored chain answer, no stored `different` answer, and not a candidate pair of the join step.
    The pair ID holds the two unit indexes, so it stays the same when a stopped run starts again."""
    subs = join_units(len(units), llm_same_pairs(units, rows), [len(u) for u in units])
    answered = chain_answered(units, rows)
    out = []
    for s in sorted(sorted(s) for s in subs if len(s) >= 3):
        for x in range(len(s)):
            for y in range(x + 1, len(s)):
                a, b = s[x], s[y]
                if frozenset((a, b)) in answered or (a, b) in judged:
                    continue
                out.append({"pair_id": f"C{a}_{b}", "unit_a": str(a), "unit_b": str(b), "centre_distance": "",
                            "names_a": unit_line([(info[m][0], sp.get(m, 0)) for m in units[a]]),
                            "names_b": unit_line([(info[m][0], sp.get(m, 0)) for m in units[b]])})
    return out


def ask(args) -> None:
    """Ask the LLM about each candidate pair of the join step with no stored answer, and store the answers."""
    if not args.cache:
        raise SystemExit("ask needs --cache: the unit file of the candidate run")
    units = pickle.load(args.cache.open("rb"))["units"]
    cand_rows = list(csv.DictReader((RESULTS / "join_candidates_v1.tsv").open(), delimiter="\t"))
    todo = pending_pairs(cand_rows, known_answers(units, stored_rows()))
    print(f"ask: {len(cand_rows)} candidate pairs, {len(todo)} with no stored answer")
    ask_and_store(args, units, todo, "join")


def ask_chains(args) -> None:
    """Ask the LLM about each pair inside a chain of joins that no answer judged, and store the answers."""
    if not args.cache:
        raise SystemExit("ask-chains needs --cache: the unit file of the candidate run")
    data = pickle.load(args.cache.open("rb"))
    cand_rows = list(csv.DictReader((RESULTS / "join_candidates_v1.tsv").open(), delimiter="\t"))
    judged = {(int(r["unit_a"]), int(r["unit_b"])) for r in cand_rows}
    todo = chain_pairs(data["units"], data["info"], data["sp"], judged, stored_rows())
    print(f"ask-chains: {len(todo)} pairs inside chains of joins with no answer")
    ask_and_store(args, data["units"], todo, "chain")


def ask_and_store(args, units: list, todo: list[dict], question: str) -> None:
    """Ask the LLM about the pairs of `todo` (dicts with pair_id, unit_a, unit_b, names_a, names_b, centre_distance),
    keep the raw answers in the run folder, and store all answers of the run in subject_pair_answers."""
    from torko.enrich.subjects.subject_pair_ask import BATCH_PAIRS, DEFAULT_LLM, PROMPTS, ask_pairs, read_done
    prompt = PROMPT_OF[question]
    if args.sample:
        todo = todo[:args.sample]
    out = RUNS / args.run / f"answers_{question}.jsonl"
    asked = read_done(out)
    left = [r for r in todo if r["pair_id"] not in asked]
    calls = -(-len(left) // BATCH_PAIRS)
    chars = sum(len(r["names_a"]) + len(r["names_b"]) for r in left)
    prompt_chars = len((PROMPTS / prompt).read_text(encoding="utf-8"))
    print(f"{len(left)} pairs not asked in this run, prompt {prompt}, {calls} calls, about "
          f"{(chars + calls * prompt_chars) // 4:,} input tokens")
    if args.dry_run:
        return
    if len(left) > args.max_pairs:
        raise SystemExit(f"{len(left)} pairs is more than --max-pairs {args.max_pairs}. Check the cost, then run "
                         f"again with a higher --max-pairs, or with --sample N.")
    model = args.model or DEFAULT_LLM
    failed = ask_pairs([(r["pair_id"], r["names_a"], r["names_b"]) for r in left], out, "llm", model, prompt=prompt,
                       workers=args.workers, tries=args.tries, thinking=args.thinking) if left else 0
    store_answers(units, {r["pair_id"]: r for r in todo}, read_done(out), model, question, prompt)
    if failed:
        sys.exit(1)


def store_answers(units: list, cand: dict, answers: dict, model: str, question: str, prompt: str) -> None:
    from torko.db.engine import get_engine
    from torko.llm.client import model_id
    from torko.enrich.subjects.subject_answers import add_rows
    rows = answer_table_rows(units, cand, answers, question)
    with get_engine().begin() as conn:
        added = add_rows(conn, rows, prompt.rsplit(".", 1)[0], model_id(conn, model))
    print(f"stored: {added} new rows in subject_pair_answers, from {len(rows)} answers of this run "
          f"(same {sum(r['decision'] == 'same' for r in rows)})")


# ---------- recheck: ask a model again about stored answers ----------

RUNS = RESULTS.parent / "runs"
LIMITS = (0.5, 0.6, 0.65, 0.7, 0.75, 0.8, 0.85, 0.9)
PAIR_COLUMNS = ["pair_id", "source", "name_ids_a", "name_ids_b", "stored_decision", "stored_confidence",
                "names_a", "names_b"]


def stored_sample(rows: dict[str, list[dict]], n: int, seed: int = 17, exclude: set | None = None) -> list[dict]:
    """rows: decision -> stored rows. Draw n rows, half of each decision. A row with a confidence that is not
    `high` or `low` (for example `reused`) is not drawn, because its stored answer is not known in full.
    exclude: pairs of name ID keys, as frozensets, that are not drawn, for example the pairs of an earlier run."""
    from torko.enrich.subjects.subject_pair_ask import CONFIDENCES
    rng = random.Random(seed)
    exclude = exclude or set()
    out = []
    for i, decision in enumerate(DECISIONS):
        pool = [r for r in rows.get(decision, []) if r.get("confidence") in CONFIDENCES
                and frozenset((r.get("name_ids_a"), r.get("name_ids_b"))) not in exclude]
        take = n // 2 + (n % 2 if i == 0 else 0)
        out += [dict(r, stored_decision=decision) for r in rng.sample(pool, min(take, len(pool)))]
    return out


def name_lines(conn, keys: set[str], show: int = SHOW_NAMES) -> dict[str, str]:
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
            out[k] = unit_line(sorted((found[m] for m in members), key=lambda x: (-x[1], x[0])), show)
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


PROMPT_OF = {"join": "join_v1.md", "chain": "chain_v2.md"}   # the prompt of each question


def answer_file_name(judge: str, thinking: str | None = None, prompt: str | None = None) -> str:
    """The answer file of a judge in a run folder. Each thinking level of the LLM, and each prompt that is not the
    default of the question, gets its own file."""
    if thinking and judge != "llm":
        raise SystemExit("--thinking applies only to --judge llm")
    parts = [judge] + ([thinking] if thinking else []) + ([prompt.rsplit(".", 1)[0]] if prompt else [])
    return f"answers_{'-'.join(parts)}.jsonl"


def recheck(args) -> None:
    from torko.enrich.subjects.subject_pair_ask import BATCH_PAIRS, DEFAULT_LLM, JOIN_PROMPT, PROMPTS, ask_pairs, read_done
    run = RUNS / args.run
    pairs_path = run / "pairs.tsv"
    if not pairs_path.exists():
        if not args.sample:
            raise SystemExit(f"{pairs_path} does not exist. Give --sample N to draw the pairs.")
        from torko.db.engine import get_engine
        joins = [r for r in stored_rows() if r["question"] == args.question]
        stored = {d: [r for r in joins if r["decision"] == d] for d in DECISIONS}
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
                w.writerow([f"R{i:04d}", f"subject_pair_answers {args.question}",
                            r["name_ids_a"], r["name_ids_b"], r["stored_decision"], r["confidence"],
                            lines[r["name_ids_a"]], lines[r["name_ids_b"]]])
        print(f"drew {len(keep)} stored pairs -> {pairs_path}")
    pairs = list(csv.DictReader(pairs_path.open(), delimiter="\t"))
    prompt = args.prompt or PROMPT_OF[args.question]
    if not (PROMPTS / prompt).exists():
        raise SystemExit(f"{PROMPTS / prompt} does not exist")
    out = run / answer_file_name(args.judge, args.thinking, args.prompt)
    todo = [p for p in pairs if p["pair_id"] not in read_done(out)]
    chars = sum(len(p["names_a"]) + len(p["names_b"]) for p in todo)
    prompt_chars = len((PROMPTS / prompt).read_text(encoding="utf-8"))
    calls = -(-len(todo) // BATCH_PAIRS) if args.judge == "llm" else len(todo)
    print(f"recheck: {len(pairs)} pairs, {len(todo)} with no {args.judge} answer, {calls} calls, about "
          f"{(chars + calls * prompt_chars) // 4:,} input tokens")
    if not args.dry_run and todo:
        from torko.llm.decision_model import MODEL
        model = args.model or (DEFAULT_LLM if args.judge == "llm" else MODEL)
        ask_pairs([(p["pair_id"], p["names_a"], p["names_b"]) for p in todo], out, args.judge, model,
                  workers=args.workers, tries=args.tries, thinking=args.thinking, prompt=prompt)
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


def recheck_labels(args) -> None:
    """Ask the LLM again for the label of a sample of subjects with a stored label, and print both labels side by
    side. A label is free text, so a person reads the pairs. It writes only into its run folder."""
    from torko.enrich.subjects.subject_label_ask import SHOW_NAMES as LABEL_NAMES, ask_labels as ask_llm_labels
    from torko.enrich.subjects.subject_pair_ask import DEFAULT_LLM, read_done
    run = RUNS / args.run
    path = run / "label_subjects.tsv"
    if not path.exists():
        if not args.sample:
            raise SystemExit(f"{path} does not exist. Give --sample N to draw the subjects.")
        from torko.db.engine import get_engine
        stored = [{"name_ids": k, "label": label} for k, (label, source) in sorted(read_labels().items())
                  if source == "llm"]
        drawn = random.Random(args.seed).sample(stored, min(len(stored), args.sample * 2))
        with get_engine().connect() as conn:
            lines = name_lines(conn, {r["name_ids"] for r in drawn}, LABEL_NAMES)
        keep = [r for r in drawn if r["name_ids"] in lines][:args.sample]
        run.mkdir(parents=True, exist_ok=True)
        with path.open("w", newline="") as f:
            w = csv.writer(f, delimiter="\t")
            w.writerow(["subject_id", "name_ids", "stored_label", "names"])
            for i, r in enumerate(keep, 1):
                w.writerow([f"L{i:04d}", r["name_ids"], r["label"], lines[r["name_ids"]]])
        print(f"drew {len(keep)} subjects with a stored label -> {path}")
    subjects = list(csv.DictReader(path.open(), delimiter="\t"))
    from torko.enrich.subjects.subject_label_ask import LABEL_PROMPT
    out = run / f"labels_llm-{LABEL_PROMPT.rsplit('.', 1)[0]}.jsonl"
    todo = [s for s in subjects if s["subject_id"] not in read_done(out, "subject")]
    print(f"recheck-labels: {len(subjects)} subjects, {len(todo)} with no new label")
    if not args.dry_run and todo:
        ask_llm_labels([(s["subject_id"], s["names"], s["name_ids"]) for s in todo], out, args.model or DEFAULT_LLM,
                       args.workers, args.tries, args.thinking)
    new = read_done(out, "subject")
    equal = sum(new[s["subject_id"]]["label"].casefold() == s["stored_label"].casefold()
                for s in subjects if s["subject_id"] in new)
    print(f"\n{equal} of {len(new)} new labels are the same text as the stored label (no case)")
    for s in subjects:
        if s["subject_id"] in new:
            print(f"  {s['subject_id']}  old: {s['stored_label']}\n         new: {new[s['subject_id']]['label']}\n"
                  f"         names: {s['names'][:150]}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["candidates", "ask", "ask-chains", "approach-a", "ask-labels", "final", "compare", "subjects", "recheck", "recheck-labels"])
    ap.add_argument("--cache", type=Path)
    ap.add_argument("--folder", type=Path)
    ap.add_argument("--max-dist", type=float, default=MAX_DIST)
    ap.add_argument("--relabels", type=Path)
    ap.add_argument("--run", help="ask, ask-chains, recheck: the name of the run folder in runs/")
    ap.add_argument("--max-pairs", type=int, default=MAX_PAIRS,
                    help=f"ask, ask-chains: stop before a run of more pairs than this (default {MAX_PAIRS})")
    ap.add_argument("--sample", type=int, help="ask, ask-chains: ask only N pairs. recheck: the count of stored pairs to draw")
    ap.add_argument("--judge", choices=("llm", "decision"), default="llm", help="recheck: the model that answers")
    ap.add_argument("--model", help="ask, ask-chains, recheck: the model name (default: the default of the judge)")
    ap.add_argument("--workers", type=int, default=4, help="ask, ask-chains, recheck: calls at the same time (default 4)")
    ap.add_argument("--tries", type=int, default=3, help="ask, ask-chains, recheck: calls for one request before it fails (default 3)")
    ap.add_argument("--dry-run", action="store_true", help="ask, ask-chains, recheck: print the counts, call no model")
    ap.add_argument("--thinking", choices=("low", "medium", "high"),
                    help="ask, ask-chains, recheck --judge llm: the thinking level (default: the default of the model). "
                         "Each level writes its own answer file")
    ap.add_argument("--question", choices=("join", "chain"), default="join",
                    help="recheck: draw the stored answers of this question (default join)")
    ap.add_argument("--prompt", help="recheck: the prompt file in prompts/ (default: join_v1.md or chain_v2.md). "
                                     "A prompt that is not the default writes its own answer file")
    ap.add_argument("--seed", type=int, default=17, help="recheck: the seed of the random sample (default 17)")
    ap.add_argument("--exclude", nargs="+", help="recheck: do not draw the pairs of these earlier runs")
    args = ap.parse_args()
    if args.command in ("recheck", "recheck-labels", "ask", "ask-chains", "ask-labels") and not (args.run and re.fullmatch(r"[A-Za-z0-9_.-]+", args.run)):
        raise SystemExit(f"{args.command} needs --run with letters, digits, and the marks _ . - only")
    {"candidates": build, "ask": ask, "ask-chains": ask_chains, "approach-a": approach_a, "ask-labels": ask_labels, "final": final, "compare": compare,
     "subjects": subjects, "recheck": recheck,
     "recheck-labels": recheck_labels}[args.command](args)


if __name__ == "__main__":
    main()

"""Find the pairs of tags that split the stage 5 vote, ask the LLM about each new pair, and keep the review decisions.

Stage 5 links a name to a tag only when one tag gets probability 0.7 or more. When two tags mean the same thing, the
decision model divides its vote between them, and the name gets no tag. For each name with no tag, this script takes
the two tags with the highest probability. It keeps the pair when the two together reach --min-sum and the second
reaches --min-second. A pair with a merged tag is left out.

Steps:
  ask            Ask the LLM about each pair with no row in pipeline.tag_pair_answers, and store the marks there.
                 The marks: merge, broad_narrow, related, different (prompt tags/near_duplicates/prompts/merge_v2.md).
  recheck        Ask the LLM again about a sample of stored marks, and print the agreement. It writes no table.
  review-export  Write each `merge` mark with no decision to a review file outside git.
  review-import  Store the decisions of a filled review file in pipeline.tag_merge_decisions.

After review-import, run src/torko/enrich/tags/apply_tag_merges.py. The raw answers of a run go to tags/near_duplicates/runs/<name>/,
which git ignores. No step writes a file into git.

    set -a && source .env && set +a
    python -m torko.enrich.tags.split_vote_pairs ask --dry-run
    python -m torko.enrich.tags.split_vote_pairs ask --sample 50
    python -m torko.enrich.tags.split_vote_pairs recheck --sample 50
    python -m torko.enrich.tags.split_vote_pairs review-export
    python -m torko.enrich.tags.split_vote_pairs review-import tags/near_duplicates/runs/review/open_<date>.tsv --dry-run
"""
from __future__ import annotations

from torko.paths import REPO
import argparse
import csv
import random
import re
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

from sqlalchemy import text

from torko.db.engine import get_engine
from torko.enrich.subjects.subject_pair_ask import DEFAULT_LLM, batches, llm_batches, read_done
from torko.enrich.tags.tag_embed import ARMS
from torko.enrich.tags.tag_merges import add_decisions, check_decision, load_groups, read_decisions

FOLDER = REPO / "tags" / "near_duplicates"
RUNS = FOLDER / "runs"
PROMPT = FOLDER / "prompts" / "merge_v2.md"
NONE = "NONE"
MIN_SUM = 0.7
MIN_SECOND = 0.2
N_EXAMPLES = 5
TAG_TASK = ARMS["B"][0]
MARKS = ("merge", "broad_narrow", "related", "different")
CONFIDENCES = ("high", "low")
BATCH_PAIRS = 20
MAX_NOTE = 200
MAX_PAIRS = 500
ANSWER_SCHEMA = {"type": "object", "required": ["answers"], "properties": {"answers": {"type": "array", "items": {
    "type": "object", "required": ["pair", "mark", "keep", "confidence", "note"],
    "properties": {"pair": {"type": "string"}, "mark": {"type": "string", "enum": list(MARKS)},
                   "keep": {"type": "string", "enum": ["a", "b", ""]},
                   "confidence": {"type": "string", "enum": list(CONFIDENCES)}, "note": {"type": "string"}}}}}}
REVIEW_COLUMNS = ["tag_a", "tag_b", "model_keep", "confidence", "model_note", "n_names", "n_speeches",
                  "description_a", "description_b", "examples", "decision", "tag_into", "new_name", "new_type",
                  "reason"]


def split_pair(probs: dict[str, float], min_sum: float = MIN_SUM, min_second: float = MIN_SECOND):
    """Return the two top tags as ((tag, p), (tag, p)) when they split the vote, else None. NONE is not a tag."""
    top = sorted(((p, t) for t, p in probs.items() if t != NONE), reverse=True)[:2]
    if len(top) < 2:
        return None
    (p1, t1), (p2, t2) = top
    if p2 < min_second or p1 + p2 < min_sum:
        return None
    return (t1, p1), (t2, p2)


def collect(rows, min_sum: float = MIN_SUM, min_second: float = MIN_SECOND) -> dict:
    """rows: (name, type, n_speeches, probabilities). Return {(tag_a, tag_b): stats}, with tag_a < tag_b."""
    pairs = defaultdict(lambda: {"names": [], "p_a": [], "p_b": []})
    for name, etype, n_speeches, probs in rows:
        hit = split_pair(probs or {}, min_sum, min_second)
        if hit is None:
            continue
        (t1, p1), (t2, p2) = sorted(hit)
        s = pairs[(t1, t2)]
        s["names"].append((n_speeches, name, etype))
        s["p_a"].append(p1)
        s["p_b"].append(p2)
    return pairs


def clean(s: str | None) -> str:
    return (s or "").replace("\t", " ").replace("\n", " ")


def find_pairs(conn, min_sum: float = MIN_SUM, min_second: float = MIN_SECOND) -> list[dict]:
    """The pairs of today, most speeches first. Each pair is a dict with the two tags, the counts, the mean
    probabilities, the vector distance, the types, the descriptions, and up to N_EXAMPLES example names."""
    rows = conn.execute(text("""
        SELECT en.name, en.type, coalesce(k.ns, 0), en.link_raw->'answers'->'link'->'probabilities'
        FROM entity_names en
        LEFT JOIN (SELECT entity_name_id, count(DISTINCT speech_id) ns FROM speech_items
                   WHERE kept GROUP BY 1) k ON k.entity_name_id = en.id
        WHERE en.link_status = 'none'
          AND en.link_raw->'answers'->'link'->>'choice' IS DISTINCT FROM 'NONE'
    """)).all()
    tags = {r.tag: r for r in conn.execute(text(
        "SELECT id, tag, type, domain, description, status FROM tags")).all()}
    out = []
    for (a, b), s in collect(rows, min_sum, min_second).items():
        ta, tb = tags.get(a), tags.get(b)
        if ta is None or tb is None or "merged" in (ta.status, tb.status):
            continue
        ex = sorted(s["names"], reverse=True)[:N_EXAMPLES]
        out.append({
            "tag_a": a, "tag_b": b, "id_a": ta.id, "id_b": tb.id, "n_names": len(s["names"]),
            "n_speeches": sum(n for n, _, _ in s["names"]),
            "mean_p_a": round(sum(s["p_a"]) / len(s["p_a"]), 2), "mean_p_b": round(sum(s["p_b"]) / len(s["p_b"]), 2),
            "type_a": ta.type, "type_b": tb.type, "description_a": clean(ta.description),
            "description_b": clean(tb.description),
            "examples": " | ".join(f"{name} ({etype}, {n})" for n, name, etype in ex),
        })
    dist = {}
    for p in out:
        dist[(p["tag_a"], p["tag_b"])] = conn.execute(text("""
            SELECT x.embedding <=> y.embedding FROM tag_embeddings x, tag_embeddings y
            WHERE x.tag_id = :a AND y.tag_id = :b AND x.task_type = :t AND y.task_type = :t
        """), {"a": p["id_a"], "b": p["id_b"], "t": TAG_TASK}).scalar()
    for p in out:
        d = dist[(p["tag_a"], p["tag_b"])]
        p["distance"] = None if d is None else round(d, 3)
    out.sort(key=lambda r: (-r["n_speeches"], -r["n_names"], r["tag_a"], r["tag_b"]))
    return out


def pair_id(p: dict) -> str:
    """A stable ID of a pair: the two tag IDs. A stopped run that starts again finds the same IDs."""
    return f"T{p['id_a']}_{p['id_b']}"


def pair_block(p: dict) -> str:
    pid = pair_id(p)
    dist = "unknown" if p["distance"] is None else p["distance"]
    return (f"<<<PAIR {pid}>>>\n"
            f"a: {p['tag_a']} ({p['type_a']}). {p['description_a']}\n"
            f"b: {p['tag_b']} ({p['type_b']}). {p['description_b']}\n"
            f"mean probability: a {p['mean_p_a']}, b {p['mean_p_b']}. Vector distance: {dist}. "
            f"Speeches: {p['n_speeches']}.\n"
            f"examples: {p['examples']}\n<<<END {pid}>>>\n")


def check_answers(answers: list[dict], ids: list[str]) -> tuple[list[dict], list[str]]:
    """The answer rows of one request, and the problems. A problem means that the request is asked again.
    The request must get one answer for each pair, in its order. A merge must name the kept tag, and only a merge."""
    problems = []
    got = [a.get("pair") for a in answers]
    if got != ids:
        problems.append(f"the pairs are not the pairs of the request in the same order: {len(got)} answers for "
                        f"{len(ids)} pairs")
    for a in answers:
        pid, mark, keep = a.get("pair"), a.get("mark"), a.get("keep")
        if mark not in MARKS:
            problems.append(f"unknown mark {mark!r} for {pid!r}")
        if (mark == "merge") != (keep in ("a", "b")):
            problems.append(f"the mark {mark!r} of {pid!r} has the keep value {keep!r}")
        if a.get("confidence") not in CONFIDENCES:
            problems.append(f"unknown confidence {a.get('confidence')!r} for {pid!r}")
        note = a.get("note") or ""
        if len(note) > MAX_NOTE or "\t" in note or "\n" in note:
            problems.append(f"the note of {pid!r} is too long or holds a tab or a line break")
    rows = [{"pair": a["pair"], "mark": a["mark"], "keep": a["keep"] or None, "confidence": a["confidence"],
             "note": a.get("note") or None} for a in answers]
    return rows, problems


def answer_row(p: dict, ans: dict) -> dict:
    """The table row of one checked answer. keep goes from `a` or `b` to the tag name."""
    keep = {"a": p["tag_a"], "b": p["tag_b"]}.get(ans["keep"] or "")
    return {"tag_a": p["tag_a"], "tag_b": p["tag_b"], "mark": ans["mark"], "keep": keep,
            "confidence": ans["confidence"], "note": ans["note"]}


def answered(conn) -> dict[tuple[str, str], dict]:
    """The newest stored mark of each pair."""
    rows = conn.execute(text("""
        SELECT DISTINCT ON (tag_a, tag_b) tag_a, tag_b, mark, keep, confidence, note, prompt_version
        FROM pipeline.tag_pair_answers ORDER BY tag_a, tag_b, id DESC""")).all()
    return {(r.tag_a, r.tag_b): dict(r._mapping) for r in rows}


def ask(pairs: list[dict], run: Path, model: str, workers: int, prompt: Path = PROMPT) -> tuple[dict, dict, int]:
    """Ask each pair with no line in the answer file of the run. Returns (answers by pair ID, tokens, failed count)."""
    out = run / "answers.jsonl"
    done = read_done(out)
    todo = [p for p in pairs if pair_id(p) not in done]
    failed, tokens = llm_batches(
        batches(todo, BATCH_PAIRS), out, model, prompt.read_text(encoding="utf-8"), ANSWER_SCHEMA, "answers",
        lambda batch: "\n".join(pair_block(p) for p in batch),
        lambda answers, batch: check_answers(answers, [pair_id(p) for p in batch]),
        {"model": model, "prompt": prompt.stem}, workers)
    for batch, problems in failed[:5]:
        print(f"  NO ANSWER for {len(batch)} pairs: {'; '.join(problems[:2])}", flush=True)
    return read_done(out), tokens, sum(len(b) for b, _ in failed)


def print_tokens(model: str, tokens: dict) -> None:
    print(f"model {model}. Tokens: input {tokens['input']:,}, output {tokens['output']:,}, "
          f"thinking {tokens['thinking']:,}", flush=True)


def cmd_ask(args) -> None:
    engine = get_engine()
    with engine.connect() as conn:
        pairs = find_pairs(conn, args.min_sum, args.min_second)
        have = answered(conn)
    todo = [p for p in pairs if (p["tag_a"], p["tag_b"]) not in have]
    if args.sample:
        todo = random.Random(args.seed).sample(todo, min(args.sample, len(todo)))
    print(f"pairs today {len(pairs)}, with a stored mark {len(pairs) - len([p for p in pairs if (p['tag_a'], p['tag_b']) not in have])}, "
          f"to ask {len(todo)}", flush=True)
    if args.dry_run or not todo:
        return
    if len(todo) > args.max_pairs:
        raise SystemExit(f"stopped: {len(todo)} pairs is more than --max-pairs {args.max_pairs}")
    run = RUNS / (args.run or f"ask_{date.today()}")
    got, tokens, failed = ask(todo, run, args.model, args.workers, args.prompt)
    print_tokens(args.model, tokens)
    rows = [answer_row(p, got[pair_id(p)]) for p in todo if pair_id(p) in got]
    from torko.llm.client import model_id
    with engine.begin() as conn:
        mid = model_id(conn, args.model)
        have = answered(conn)
        rows = [r for r in rows if (r["tag_a"], r["tag_b"]) not in have]
        if rows:
            conn.execute(text("""
                INSERT INTO pipeline.tag_pair_answers (tag_a, tag_b, mark, keep, confidence, note, model_id,
                                                       prompt_version)
                VALUES (:tag_a, :tag_b, :mark, :keep, :confidence, :note, :m, :v)"""),
                [dict(r, m=mid, v=args.prompt.stem) for r in rows])
    print(f"stored {len(rows)} marks: {dict(Counter(r['mark'] for r in rows))}. No answer: {failed}.", flush=True)


def agreement(pairs: list[dict], old: dict, new: dict, decided: dict) -> None:
    """Print the old mark against the new mark, and the new mark against the decision of the review."""
    table = Counter()
    for p in pairs:
        n = new.get(pair_id(p))
        if n:
            table[(old[(p["tag_a"], p["tag_b"])]["mark"], n["mark"])] += 1
    total = sum(table.values())
    same = sum(v for (a, b), v in table.items() if a == b)
    print(f"equal marks: {same} of {total}")
    print("old \\ new".ljust(14) + "".join(m.ljust(14) for m in MARKS))
    for a in MARKS:
        print(a.ljust(14) + "".join(str(table[(a, b)]).ljust(14) for b in MARKS))
    review = Counter()
    for p in pairs:
        d, n = decided.get(frozenset((p["tag_a"], p["tag_b"]))), new.get(pair_id(p))
        if d and n:
            review[(d, n["mark"] == "merge")] += 1
    if review:
        print(f"review said merge: the new run says merge {review[('merge', True)]}, "
              f"not merge {review[('merge', False)]}")
        print(f"review said no: the new run says merge {review[('no', True)]}, not merge {review[('no', False)]}")


def read_inputs(conn, path: Path) -> list[dict]:
    """The pairs of an old input file (the columns of find_pairs), for example the rows that the reviewers of an
    earlier flow saw. A merged tag has no pair today, so only such a file can give the pairs of the old merges.
    A tag that is not in the table under its name gets a negative ID, so that each pair still has an ID."""
    ids = dict(conn.execute(text("SELECT tag, id FROM tags")).all())
    out = []
    with path.open(encoding="utf-8", newline="") as f:
        for n, r in enumerate(csv.DictReader(f, delimiter="\t"), 1):
            a, b = sorted((r["tag_a"], r["tag_b"]))
            if a != r["tag_a"]:
                r = {**r, **{k + s1: r[k + s2] for k in ("type_", "description_", "mean_p_")
                             for s1, s2 in (("a", "b"), ("b", "a"))}}
            out.append({**r, "tag_a": a, "tag_b": b, "id_a": ids.get(a, -2 * n), "id_b": ids.get(b, -2 * n - 1),
                        "distance": r.get("distance") or None})
    return out


def prompt_pairs(prompt: Path) -> set[frozenset]:
    """The pairs that a prompt names as an example: two names in backticks in one line. A check must not ask them."""
    out = set()
    for line in prompt.read_text(encoding="utf-8").splitlines():
        names = re.findall(r"`([^`]+)`", line)
        out |= {frozenset((a, b)) for a in names for b in names if a != b}
    return out


def run_pairs(name: str) -> set[str]:
    """The pair IDs that the run folder of an earlier check asked."""
    return set(read_done(RUNS / name / "answers.jsonl"))


def cmd_recheck(args) -> None:
    """A sample of stored marks, the same share of each mark, plus every pair that the review rejected."""
    engine = get_engine()
    with engine.connect() as conn:
        if args.inputs:
            pairs = {(p["tag_a"], p["tag_b"]): p for p in read_inputs(conn, args.inputs)}
        else:
            pairs = {(p["tag_a"], p["tag_b"]): p for p in find_pairs(conn, args.min_sum, args.min_second)}
        have = answered(conn)
        rows = read_decisions(conn)
    decided = {frozenset((r["tag_from"], r["tag_into"])): r["decision"] for r in rows if r["decision"] != "target"}
    skip = prompt_pairs(args.prompt)
    excluded = set().union(*(run_pairs(n) for n in args.exclude)) if args.exclude else set()
    old = {k: v for k, v in have.items() if v["prompt_version"] == args.of and k in pairs
           and frozenset(k) not in skip and pair_id(pairs[k]) not in excluded}
    rng = random.Random(args.seed)
    by_mark = defaultdict(list)
    for k, v in sorted(old.items()):
        by_mark[v["mark"]].append(k)
    per = max(1, args.sample // len(MARKS))
    keys = [k for m in MARKS for k in rng.sample(by_mark[m], min(per, len(by_mark[m])))]
    if args.accepted:
        ok = [k for k in sorted(old) if decided.get(frozenset(k)) == "merge" and k not in keys]
        keys += rng.sample(ok, min(args.accepted, len(ok)))
    if args.with_rejected:
        keys += [k for k in sorted(old) if decided.get(frozenset(k)) == "no" and k not in keys]
    if args.same_as:
        ids = run_pairs(args.same_as)
        keys = [k for k in sorted(old) if pair_id(pairs[k]) in ids]
    sample = [pairs[k] for k in keys]
    print(f"stored marks of {args.of} with an input row: {len(old)}. Sample: {len(sample)}", flush=True)
    if args.dry_run:
        return
    got, tokens, failed = ask(sample, RUNS / (args.run or f"recheck_{date.today()}"), args.model, args.workers,
                              args.prompt)
    print_tokens(args.model, tokens)
    agreement(sample, old, got, decided)
    for p in sample:
        n, o = got.get(pair_id(p)), old[(p["tag_a"], p["tag_b"])]
        if n and n["mark"] != o["mark"]:
            print(f"  {p['tag_a']} | {p['tag_b']}: old {o['mark']}, new {n['mark']} ({n['confidence']}). {n['note'] or ''}")


def open_merges(have: dict, decisions: list[dict]) -> list[tuple[str, str]]:
    """The pairs whose newest mark is `merge` and that have no decision."""
    decided = {frozenset((r["tag_from"], r["tag_into"])) for r in decisions if r["decision"] != "target"}
    return sorted(k for k, v in have.items() if v["mark"] == "merge" and frozenset(k) not in decided)


def cmd_review_export(args) -> None:
    with get_engine().connect() as conn:
        have = answered(conn)
        todo = open_merges(have, read_decisions(conn))
        stats = {(p["tag_a"], p["tag_b"]): p for p in find_pairs(conn, args.min_sum, args.min_second)} if todo else {}
    out = args.out or RUNS / "review" / f"open_{date.today()}.tsv"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=REVIEW_COLUMNS, delimiter="\t")
        w.writeheader()
        for k in todo:
            a, s = have[k], stats.get(k, {})
            w.writerow({"tag_a": k[0], "tag_b": k[1], "model_keep": a["keep"], "confidence": a["confidence"],
                        "model_note": clean(a["note"]), "n_names": s.get("n_names", ""),
                        "n_speeches": s.get("n_speeches", ""), "description_a": s.get("description_a", ""),
                        "description_b": s.get("description_b", ""), "examples": s.get("examples", ""),
                        "tag_into": a["keep"]})
    print(f"open merge marks: {len(todo)}. Written: {out}")
    print("Fill the column decision with merge or no. tag_into is the kept tag of a merge. Add a line with decision "
          "target, an empty tag_a and tag_b, and the kept tag in tag_into, for a group with no clear kept tag.")


def review_rows(rows: list[dict]) -> tuple[list[dict], list[str]]:
    """The decision rows of a filled review file, and the problems. A line with no decision is skipped."""
    out, problems = [], []
    for n, r in enumerate(rows, 2):
        d = (r.get("decision") or "").strip()
        if not d:
            continue
        a, b, into = (r.get("tag_a") or "").strip(), (r.get("tag_b") or "").strip(), (r.get("tag_into") or "").strip()
        row = {"decision": d, "tag_into": into, "new_name": (r.get("new_name") or "").strip() or None,
               "new_type": (r.get("new_type") or "").strip() or None, "reason": (r.get("reason") or "").strip() or None}
        if d == "merge":
            if into not in (a, b):
                problems.append(f"line {n}: tag_into {into!r} is not one of the pair")
                continue
            row["tag_from"] = b if into == a else a
        elif d == "no":
            row.update(tag_from=a, tag_into=b)
        elif d == "target":
            row["tag_from"] = None
        out.append(row)
    return out, problems


def cmd_review_import(args) -> None:
    with args.file.open(encoding="utf-8", newline="") as f:
        rows, problems = review_rows(list(csv.DictReader(f, delimiter="\t")))
    engine = get_engine()
    with engine.begin() as conn:
        tags = set(conn.execute(text("SELECT tag FROM tags")).scalars())
        problems += [f"{r['tag_from']} | {r['tag_into']}: {p}" for r in rows for p in check_decision(r, tags)]
        if problems:
            for p in problems[:20]:
                print(f"  PROBLEM: {p}")
            raise SystemExit("stopped before any write")
        added = add_decisions(conn, rows, imported_from=None)
        try:
            groups = load_groups(conn)
        except ValueError as e:
            raise SystemExit(f"stopped, nothing written: {e}. Add a target line for that group.")
        print(f"decisions in the file {len(rows)}: {dict(Counter(r['decision'] for r in rows))}. New rows {added}. "
              f"Groups now {len(groups)}, merged tags {sum(len(g.members) for g in groups)}.")
        if args.dry_run:
            conn.rollback()
            print("dry run: nothing written")
        else:
            print("Next: python -m torko.enrich.tags.apply_tag_merges --dry-run")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("ask", "recheck", "review-export"):
        p = sub.add_parser(name)
        p.add_argument("--min-sum", type=float, default=MIN_SUM)
        p.add_argument("--min-second", type=float, default=MIN_SECOND)
        if name != "review-export":
            p.add_argument("--dry-run", action="store_true", help="print the counts and call no model")
            p.add_argument("--sample", type=int, default=0 if name == "ask" else 40)
            p.add_argument("--seed", type=int, default=20)
            p.add_argument("--model", default=DEFAULT_LLM)
            p.add_argument("--workers", type=int, default=4)
            p.add_argument("--run", help="the name of the run folder")
            p.add_argument("--prompt", type=Path, default=PROMPT, help="the prompt file")
    sub.choices["ask"].add_argument("--max-pairs", type=int, default=MAX_PAIRS)
    sub.choices["recheck"].add_argument("--of", default="job_folder", help="the prompt version of the stored marks")
    sub.choices["recheck"].add_argument("--inputs", type=Path,
                                        help="read the pairs from this file, not from the finder of today")
    sub.choices["recheck"].add_argument("--same-as", help="ask exactly the pairs that this run folder asked")
    sub.choices["recheck"].add_argument("--exclude", nargs="*", default=[],
                                        help="leave out the pairs that these run folders asked")
    sub.choices["recheck"].add_argument("--accepted", type=int, default=0,
                                        help="also ask this many pairs whose merge the review accepted")
    sub.choices["recheck"].add_argument("--with-rejected", action="store_true",
                                        help="also ask each pair whose merge the review rejected")
    sub.choices["review-export"].add_argument("--out", type=Path)
    p = sub.add_parser("review-import")
    p.add_argument("file", type=Path)
    p.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    {"ask": cmd_ask, "recheck": cmd_recheck, "review-export": cmd_review_export,
     "review-import": cmd_review_import}[args.cmd](args)


if __name__ == "__main__":
    main()

"""Step 5 of the bill step: merge the spellings of one bill, then give each bill one summary.

The merge:
1. Exact: the same bill_key is the same bill. bill_extract.py already makes one bills row for each key.
2. Candidates: two bills of the same year whose names have a pg_trgm similarity of MIN_SIMILARITY or more.
3. Hard rules in code: a pair is never a candidate when the Lok Sabha terms differ, when the years differ, when the amendment numbers differ,
   when the digits in the two names differ ("No. 2" and "No. 3"), or when the ordinal words differ
   ("Second Amendment" and "Amendment").
4. The decision model reads both names, their debate titles, and their summaries, and answers: same bill,
   different bill, or unsure. A pair merges only when "same" has a probability of SAME_P or more.
5. The answers go to the table pipeline.bill_merge_answers, which only takes new rows. --apply reads the newest
   answer of each pair and sets bills.merged_into, so a rebuild applies the merges again with no model call.
   The kept bill of a group is the bill with the most debates. --apply stops when the table is empty.

The summary of each kept bill (bills.summary), with --summaries:
- no summary in its debates: NULL.
- one distinct summary: a copy, with no model call (summary_model_id NULL).
- two or more: an LLM joins them (--join-sample N calls the Gemini API for at most 15 bills).
  The prompt is prompts/bills/merge_summary_v1.md. It uses only the given summaries and adds nothing.
  --join-all joins each bill with no joined summary, and each bill whose summaries changed since the join:
  bills.summary_input_sha256 keeps the hash of the joined text. A failed call keeps the old summary.
  A bill that lost a debate has no hash (retire.py). It is joined again, or it loses its joined summary when none of its
  debates has a summary any more.

    set -a && source .env && set +a
    python -m torko.enrich.bills.merge_bills --candidates            # print the candidate counts, call no model
    python -m torko.enrich.bills.merge_bills --judge                 # decision model, adds its answers to the table
    python -m torko.enrich.bills.merge_bills --apply                 # set bills.merged_into from the table
    python -m torko.enrich.bills.merge_bills --summaries             # copy the single summaries, list the rest
    python -m torko.enrich.bills.merge_bills --join-sample 12        # join the summaries of 12 bills with the Gemini API
    python -m torko.enrich.bills.merge_bills --join-all --dry-run    # count the bills to join, call no model
"""
from __future__ import annotations

from torko.paths import REPO
from torko import paths
import argparse
import hashlib
import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path


from sqlalchemy import text

from torko.enrich.bills.bill_extract import bill_key
from torko.db.engine import get_engine
from torko.llm.client import ApiError, api_key, generate, model_id
from torko.jobs import guard

ROOT = REPO
PROMPTS = paths.PROMPTS / "bills"
MIN_SIMILARITY = 0.6
SAME_P = 0.7
QUESTIONS_VERSION = "m1"
SUMMARY_PROMPT_VERSION = "merge_summary_v1"
DEFAULT_MODEL = "gemini-3.8-flash"
MAX_JOIN_SAMPLE = 15

ORDINAL_WORDS = {
    "first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth", "eleventh",
    "twelfth", "thirteenth", "fourteenth", "fifteenth", "sixteenth", "seventeenth", "eighteenth", "nineteenth",
    "twentieth", "thirtieth", "fortieth", "fiftieth", "sixtieth", "seventieth", "eightieth", "ninetieth",
    "hundredth", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety", "hundred",
}
SAME = {
    "same": "Both names are spellings of one bill: the same bill of the same year.",
    "different": "The names are two different bills.",
    "unsure": "The text does not show if the two names are one bill.",
}


def number_marks(name: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The digits and the ordinal words of a name, in order. Two names with different marks are different bills."""
    low = (name or "").lower()
    digits = tuple(re.findall(r"\d+", low))
    words = tuple(w for w in re.findall(r"[a-z]+", low.replace("-", " ")) if w in ORDINAL_WORDS)
    return digits, words


def blocked(a: dict, b: dict) -> str | None:
    """Why the pair can never merge, or None. a and b hold loksabha, name, year, and amendment_ordinal.

    A bill does not continue into a new Lok Sabha, so two bills of different terms are two bills.
    """
    if a["loksabha"] != b["loksabha"]:
        return "term"
    if a["year"] != b["year"]:
        return "year"
    if (a.get("amendment_ordinal") or None) != (b.get("amendment_ordinal") or None):
        return "amendment number"
    if number_marks(a["name"])[0] != number_marks(b["name"])[0]:
        return "digits"
    if number_marks(a["name"])[1] != number_marks(b["name"])[1]:
        return "ordinal words"
    return None


def kept_bills(conn) -> dict[int, dict]:
    """Every bill that a kept debate_bills row uses, with its debate titles and summaries."""
    rows = conn.execute(text("""
        SELECT b.id, b.name, b.year, b.loksabha, b.bill_key, b.amendment_ordinal,
               array_agg(DISTINCT regexp_replace(coalesce(g.title, ''), '\\s+', ' ', 'g')) AS titles,
               array_remove(array_agg(DISTINCT d.summary), NULL) AS summaries,
               count(DISTINCT d.id) AS n_debates
        FROM bills b
        JOIN debate_bills d ON d.bill_id = b.id AND d.kept
        JOIN debates g ON g.id = d.debate_id
        GROUP BY b.id
    """)).mappings().all()
    return {r["id"]: dict(r) for r in rows}


def candidate_pairs(conn, bills: dict[int, dict]) -> tuple[list[tuple[int, int, float]], dict[str, int]]:
    rows = conn.execute(text("""
        SELECT x.id, y.id, similarity(lower(x.name), lower(y.name))
        FROM bills x JOIN bills y ON x.year = y.year AND x.id < y.id
        WHERE x.id = ANY(:ids) AND y.id = ANY(:ids) AND similarity(lower(x.name), lower(y.name)) >= :s
    """), {"ids": list(bills), "s": MIN_SIMILARITY}).all()
    pairs, why = [], {}
    for a, b, s in rows:
        reason = blocked(bills[a], bills[b])
        if reason:
            why[reason] = why.get(reason, 0) + 1
        else:
            pairs.append((a, b, float(s)))
    return pairs, why


def pair_state(a: dict, b: dict) -> str:
    def one(label: str, x: dict) -> str:
        titles = "\n".join(f"  - {t.strip()[:300]}" for t in x["titles"][:3])
        summary = x["summaries"][0] if x["summaries"] else "(no summary)"
        return f"{label}: {x['name']}, {x['year']}\nDebate titles:\n{titles}\nSummary: {summary}"
    return ("Two bill names from debates of the Lok Sabha, the lower house of the Parliament of India. "
            "Each name has a year, the titles of its debates, and a summary of what the bill does.\n\n"
            + one("Name A", a) + "\n\n" + one("Name B", b))


MERGE_COLUMNS = ["key_a", "key_b", "name_a", "name_b", "similarity", "p_same", "p_different", "p_unsure", "decision",
                 "judged_by"]


def read_merges(conn) -> list[dict]:
    """The newest answer of each pair, from pipeline.bill_merge_answers."""
    return [dict(r._mapping) for r in conn.execute(text(f"""
        SELECT DISTINCT ON (key_a, key_b) {', '.join(MERGE_COLUMNS)}
        FROM pipeline.bill_merge_answers ORDER BY key_a, key_b, id DESC"""))]


def add_merges(conn, rows: list[dict], imported_from: str | None = None) -> None:
    """Adds new answers. An older answer of the same pair stays in the table, and the newest one wins."""
    if rows:
        conn.execute(text(f"""
            INSERT INTO pipeline.bill_merge_answers ({', '.join(MERGE_COLUMNS)}, imported_from)
            VALUES ({', '.join(':' + c for c in MERGE_COLUMNS)}, :imported_from)"""),
            [{**{c: r[c] for c in MERGE_COLUMNS}, "imported_from": imported_from} for r in rows])


def check_merges_exist(rows: list[dict]) -> None:
    """--apply first clears each merge. With no answers, it would undo every merge, so it stops."""
    if not rows:
        raise SystemExit("stopped: pipeline.bill_merge_answers has no rows. Copy them before --apply.")


def groups(pairs: list[tuple[str, str]]) -> list[set[str]]:
    """Joins the merged pairs into groups. A chain a-b, b-c is one group."""
    parent: dict[str, str] = {}

    def find(x: str) -> str:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b in pairs:
        parent[find(a)] = find(b)
    out: dict[str, set[str]] = {}
    for x in list(parent):
        out.setdefault(find(x), set()).add(x)
    return [g for g in out.values() if len(g) > 1]


def pick_kept(group: set[str], debates: dict[str, int], ids: dict[str, int]) -> str:
    """The kept key of a group: the most debates, then the lowest bills.id."""
    return min(group, key=lambda k: (-debates.get(k, 0), ids.get(k, 10 ** 9)))


def apply_merges(conn) -> dict[str, int]:
    info = conn.execute(text("""
        SELECT b.bill_key, b.id, b.loksabha, count(d.id) FILTER (WHERE d.kept) AS n
        FROM bills b LEFT JOIN debate_bills d ON d.bill_id = b.id GROUP BY b.id
    """)).all()
    ids = {key: i for key, i, _, _ in info}
    terms = {key: term for key, _, term, _ in info}
    debates = {key: n_debates for key, _, _, n_debates in info}
    answers = read_merges(conn)
    check_merges_exist(answers)
    rows = [row for row in answers if row["decision"] == "merge"]
    crossed = [row for row in rows if row["key_a"] in terms and row["key_b"] in terms
               and terms[row["key_a"]] != terms[row["key_b"]]]
    rows = [row for row in rows if row not in crossed]
    conn.execute(text("UPDATE bills SET merged_into = NULL WHERE merged_into IS NOT NULL"))
    merged = 0
    # A pair with a deleted row is left out alone. The other rows of its group still merge.
    present = [(row["key_a"], row["key_b"]) for row in rows if row["key_a"] in ids and row["key_b"] in ids]
    missing = len(rows) - len(present)
    for group in groups(present):
        target = pick_kept(group, debates, ids)
        for key in group - {target}:
            conn.execute(text("UPDATE bills SET merged_into = :t WHERE id = :id"), {"t": ids[target], "id": ids[key]})
            merged += 1
    linked = link_terms(conn)
    return {"merge_rows": len(rows), "skipped_merge_rows_of_two_terms": len(crossed),
            "bills_merged_into_another": merged, "merge_rows_with_a_missing_key": missing,
            "bills_linked_to_the_next_term": linked}


def next_links(bills: list[dict], merge_pairs: list[tuple[str, str]]) -> dict[int, int]:
    """{earlier kept id: later kept id} for two bills of the same name in adjacent terms.

    bills holds one dict for each bills row: id, kept_id, bill_key, name, year, loksabha. Two kept bills link when
    their terms are adjacent, their years are equal, and one of their rows has the same name and year key as a row
    of the other,
    or the merge file has a "merge" answer for a pair of their rows. A bill with two or more candidates in
    the next term gets no link, because the link would be a guess.
    """
    kept = {}
    for b in bills:
        entry = kept.setdefault(b["kept_id"], {"term": None, "year": b["year"], "name_keys": set()})
        entry["name_keys"].add(bill_key(b["name"], b["year"]))
        if b["id"] == b["kept_id"]:
            entry["term"] = b["loksabha"]
    owner = {b["bill_key"]: b["kept_id"] for b in bills}
    same = set()
    for a, b in merge_pairs:
        if a in owner and b in owner:
            same.add((owner[a], owner[b]))
            same.add((owner[b], owner[a]))
    found: dict[int, set[int]] = {}
    for earlier_id, earlier in kept.items():
        for later_id, later in kept.items():
            if earlier["term"] is None or later["term"] != earlier["term"] + 1 or earlier["year"] != later["year"]:
                continue
            if earlier["name_keys"] & later["name_keys"] or (earlier_id, later_id) in same:
                found.setdefault(earlier_id, set()).add(later_id)
    return {earlier_id: next(iter(later_ids)) for earlier_id, later_ids in found.items() if len(later_ids) == 1}


def link_terms(conn) -> int:
    """Sets bills.next_id on each kept bill that next_links finds. It calls no model."""
    rows = conn.execute(text("""
        SELECT b.id, coalesce(b.merged_into, b.id) AS kept_id, b.bill_key, b.name, b.year, b.loksabha
        FROM bills b WHERE EXISTS (SELECT 1 FROM debate_bills d WHERE d.bill_id = b.id AND d.kept)
    """)).mappings().all()
    pairs = [(r["key_a"], r["key_b"]) for r in read_merges(conn) if r["decision"] == "merge"]
    links = next_links([dict(r) for r in rows], pairs)
    conn.execute(text("UPDATE bills SET next_id = NULL WHERE next_id IS NOT NULL"))
    for i, j in links.items():
        conn.execute(text("UPDATE bills SET next_id = :j WHERE id = :i"), {"i": i, "j": j})
    return len(links)


def answered_pairs(rows: list[dict], judged_by: str) -> set[frozenset]:
    """The pairs with an answer of this model and question version. The order of the two keys does not matter."""
    return {frozenset((row["key_a"], row["key_b"])) for row in rows if row["judged_by"] == judged_by}


TOKENS_PER_PAIR = 1_000         # the two names and their debates, for the decision model
TOKENS_PER_JOIN_OUTPUT = 2_500  # the joined summary and the thinking of the LLM, for each bill


def judge(conn, workers: int, max_tokens: int | None = None, dry_run: bool = False) -> dict[str, int]:
    from torko.llm.decision_model import MODEL, DecisionError, api_key as decision_api_key, choice_probabilities, choice_q, decide

    bills = kept_bills(conn)
    pairs, why = candidate_pairs(conn, bills)
    old = read_merges(conn)
    done = answered_pairs(old, f"{MODEL} {QUESTIONS_VERSION}")
    todo = [(id_a, id_b, similarity) for id_a, id_b, similarity in pairs
            if frozenset((bills[id_a]["bill_key"], bills[id_b]["bill_key"])) not in done]
    print(f"{len(pairs)} candidate pairs. To ask: {len(todo)}.", flush=True)
    guard.check("merge_bills", len(todo) * TOKENS_PER_PAIR, max_tokens)
    if dry_run or not todo:
        return {"candidates": len(pairs), "asked": 0, "failed": 0}
    key = decision_api_key()
    question = {"same": choice_q("Are Name A and Name B one bill?", SAME)}

    def ask(pair):
        id_a, id_b, similarity = pair
        return pair, decide(pair_state(bills[id_a], bills[id_b]), question, key)

    new, failed = [], 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for fut in as_completed([pool.submit(ask, probs) for probs in todo]):
            try:
                (id_a, id_b, similarity), data = fut.result()
            except DecisionError as exc:
                failed += 1
                print(f"  failed: {str(exc)[:200]}", flush=True)
                continue
            probs = choice_probabilities(data["answers"]["same"], list(SAME))
            new.append({"key_a": bills[id_a]["bill_key"], "key_b": bills[id_b]["bill_key"], "name_a": bills[id_a]["name"],
                        "name_b": bills[id_b]["name"], "similarity": f"{similarity:.2f}", "p_same": f"{probs['same']:.2f}",
                        "p_different": f"{probs['different']:.2f}", "p_unsure": f"{probs['unsure']:.2f}",
                        "decision": "merge" if probs["same"] >= SAME_P else "apart", "judged_by": f"{MODEL} {QUESTIONS_VERSION}"})
    add_merges(conn, new)
    return {"candidates": len(pairs), "asked": len(todo), "failed": failed,
            "merge": sum(row["decision"] == "merge" for row in new), **{f"blocked_by_{reason.replace(' ', '_')}": v for reason, v in why.items()}}


def bill_summaries(conn) -> dict[int, list[str]]:
    """The distinct summaries of each kept bill, with the summaries of the bills merged into it."""
    rows = conn.execute(text("""
        SELECT coalesce(b.merged_into, b.id) AS kept_id, d.summary
        FROM debate_bills d JOIN bills b ON b.id = d.bill_id JOIN debates g ON g.id = d.debate_id
        WHERE d.kept AND d.summary IS NOT NULL
        ORDER BY g.loksabha, g.session, g.dbslno, g.id
    """)).all()
    out: dict[int, list[str]] = {}
    for kept_id, summary in rows:
        lst = out.setdefault(kept_id, [])
        if summary.strip() not in lst:
            lst.append(summary.strip())
    return out


def copy_single_summaries(conn) -> dict[str, int]:
    found = bill_summaries(conn)
    single = {i: s[0] for i, s in found.items() if len(s) == 1}
    conn.execute(text("UPDATE bills SET summary = NULL, summary_model_id = NULL, summary_input_sha256 = NULL "
                      "WHERE summary_model_id IS NULL"))
    # A marked bill (retire.py) with no summary left in its debates.
    conn.execute(text("UPDATE bills SET summary = NULL, summary_model_id = NULL "
                      "WHERE summary_model_id IS NOT NULL AND summary_input_sha256 IS NULL AND id <> ALL(:found)"),
                 {"found": list(found)})
    for i, s in single.items():
        conn.execute(text("UPDATE bills SET summary = :s, summary_model_id = NULL, summary_input_sha256 = NULL "
                          "WHERE id = :i"), {"s": s, "i": i})
    joined = conn.execute(text("SELECT count(*) FROM bills WHERE summary_model_id IS NOT NULL")).scalar()
    return {"bills_with_one_summary_copied": len(single),
            "bills_with_two_or_more_summaries": sum(len(s) > 1 for s in found.values()),
            "of_them_joined_by_a_model": joined}


def join_input(name: str, year: int, summaries: list[str]) -> str:
    lines = "\n".join(f"{i}. {s}" for i, s in enumerate(summaries, 1))
    return f"Bill: {name}, {year}\n\nSummaries from different debates on this bill:\n{lines}\n"


def input_hash(body: str) -> str:
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def bills_to_join(found: dict[int, list[str]], bills: list) -> list:
    """The bills with two or more summaries whose joined summary is missing or was made from another text.
    bills holds rows of (id, name, year, summary_model_id, summary_input_sha256)."""
    return [b for b in bills if len(found.get(b.id, [])) > 1 and
            (b.summary_model_id is None or b.summary_input_sha256 != input_hash(join_input(b.name, b.year, found[b.id])))]


def join_one(conn, bill, summaries: list[str], model: str, system: str, key: str) -> str | None:
    body = join_input(bill.name, bill.year, summaries)
    answer, _ = generate(model, system, body, key, JOIN_SCHEMA)
    summary = (answer.get("summary") or "").strip() or None
    if summary:
        conn.execute(text("UPDATE bills SET summary = :s, summary_model_id = :m, summary_input_sha256 = :h WHERE id = :i"),
                     {"s": summary, "m": model_id(conn, model), "h": input_hash(body), "i": bill.id})
    return summary


def join_all(engine, model: str, dry_run: bool, max_tokens: int | None = None) -> dict[str, int]:
    with engine.connect() as conn:
        found = bill_summaries(conn)
        bills = conn.execute(text("SELECT id, name, year, summary_model_id, summary_input_sha256 FROM bills "
                                  "WHERE merged_into IS NULL ORDER BY id")).all()
    todo = bills_to_join(found, bills)
    print(f"Bills with two or more summaries: {sum(len(s) > 1 for s in found.values())}. To join: {len(todo)}, "
          f"{sum(len(found[b.id]) for b in todo)} summaries. Model {model}.", flush=True)
    chars = sum(len(s) for b in todo for s in found[b.id])
    guard.check("merge_bills", chars // 4 + len(todo) * TOKENS_PER_JOIN_OUTPUT, max_tokens)
    if dry_run or not todo:
        return {"joined": 0, "failed": 0}
    system = (PROMPTS / f"{SUMMARY_PROMPT_VERSION}.md").read_text(encoding="utf-8")
    key = api_key()
    joined = failed = 0
    for bill in todo:
        try:
            with engine.begin() as conn:
                ok = join_one(conn, bill, found[bill.id], model, system, key)
        except (ApiError, json.JSONDecodeError, KeyError, IndexError) as exc:
            ok = None
            print(f"  bill {bill.id}: failed, the old summary stays ({exc!r:.200})", flush=True)
        joined += bool(ok)
        failed += not ok
    return {"joined": joined, "failed": failed}


JOIN_SCHEMA = {"type": "object", "properties": {"summary": {"type": "string"}}, "required": ["summary"]}


def join_sample(conn, n: int, model: str) -> list[dict]:

    found = {i: s for i, s in bill_summaries(conn).items() if len(s) > 1}
    todo = conn.execute(text("SELECT id, name, year FROM bills WHERE id = ANY(:ids) AND summary_model_id IS NULL "
                             "ORDER BY md5(id::text) LIMIT :n"), {"ids": list(found), "n": n}).all()
    system = (PROMPTS / f"{SUMMARY_PROMPT_VERSION}.md").read_text(encoding="utf-8")
    key = api_key()
    out = []
    for bid, name, year in todo:
        body = join_input(name, year, found[bid])
        answer, _ = generate(model, system, body, key, JOIN_SCHEMA)
        summary = (answer.get("summary") or "").strip() or None
        conn.execute(text("UPDATE bills SET summary = :s, summary_model_id = :m, summary_input_sha256 = :h WHERE id = :i"),
                     {"s": summary, "m": model_id(conn, model), "h": input_hash(body), "i": bid})
        out.append({"bill": f"{name}, {year}", "inputs": found[bid], "joined": summary})
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--candidates", action="store_true")
    mode.add_argument("--judge", action="store_true")
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--summaries", action="store_true")
    mode.add_argument("--join-sample", type=int)
    mode.add_argument("--join-all", action="store_true", help="join each bill whose summaries are not joined or changed")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--dry-run", action="store_true", help="with --join-all or --judge: print the count, call no model")
    ap.add_argument("--max-tokens", type=int, help="the token limit of this run, in place of config/token_limits.toml")
    args = ap.parse_args()
    if args.join_sample is not None and not 1 <= args.join_sample <= MAX_JOIN_SAMPLE:
        ap.error(f"--join-sample must be 1 to {MAX_JOIN_SAMPLE}")
    engine = get_engine()
    if args.candidates:
        with engine.connect() as conn:
            bills = kept_bills(conn)
            pairs, why = candidate_pairs(conn, bills)
        print(f"{len(bills)} kept bills. {len(pairs)} candidate pairs. Blocked: {why}")
        for id_a, id_b, similarity in sorted(pairs, key=lambda p: p[2])[:40]:
            print(f"  {similarity:.2f}  {bills[id_a]['name']}  |  {bills[id_b]['name']}  ({bills[id_a]['year']})")
        return
    if args.join_all:
        result = join_all(engine, args.model, args.dry_run, args.max_tokens)
        print(", ".join(f"{name}: {v}" for name, v in result.items()))
        if result["failed"]:
            raise SystemExit(1)
        return
    with engine.begin() as conn:
        if args.judge:
            result = judge(conn, args.workers, args.max_tokens, args.dry_run)
        elif args.apply:
            result = apply_merges(conn)
        elif args.summaries:
            result = copy_single_summaries(conn)
        else:
            result = {"joined": join_sample(conn, args.join_sample, args.model)}
            for joined_row in result["joined"]:
                print(json.dumps(joined_row, ensure_ascii=False, indent=1))
            result = {"joined": len(result["joined"])}
    print(", ".join(f"{name.replace('_', ' ')}: {v}" for name, v in result.items()))
    if result.get("failed"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()

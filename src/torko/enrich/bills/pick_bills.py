"""Find the bills of each uncorrected PDF debate in the official list of sansad.in.

For each debate (bill_pick.py holds the rules):
1. The closed list: the bills of pipeline.sansad_bills that were open on the sitting day.
2. The LLM reads the input text of the debate and the closed list. It picks the bills, with the printed name, a quote,
   and the role.
3. Code checks the answer against the debate text.
4. The decision model picks from the same list with no hint, and judges the role. Both picks must agree.
5. The decision model finds the existing bills row of each kept bill, with one call for each bill. When no row reaches
   ROW_P, the bill gets a new row with the official name and year.
6. The answer goes to bill_extractions, debate_bills, and bills.

A debate is stored only when all its calls succeed. A debate with a failed call is asked again on the next run.
With an empty table pipeline.sansad_bills the step asks nothing, and the debates get no bill.
HTML debates get their bills from extract_bills and judge_bills. They can be asked here only with --no-store, as a test.

Each run writes a review file in var/results/bills/.

It needs GEMINI_API_KEY and TYPESAFE_API_KEY. Run from the repo root:

    set -a && source .env && set +a
    python -m torko.enrich.bills.pick_bills --pending --dry-run
    python -m torko.enrich.bills.pick_bills --ids 66462,66466 --no-store
"""
from __future__ import annotations

import argparse
import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date

from sqlalchemy import text

from torko import paths
from torko.db.engine import get_engine
from torko.enrich.bills import bill_extract as be, bill_pick as bp
from torko.enrich.bills.judge_bills import KEEP_P
from torko.jobs import guard, status as job_status
from torko.llm import decision_model as dm
from torko.llm.client import ApiError, api_key, generate
from torko.paths import REPO, results

PROMPTS = paths.PROMPTS / "bills"
RESULTS = results("bills")
DEFAULT_MODEL = "gemini-3.8-flash"
JUDGED_BY = f"{dm.MODEL} {bp.QUESTIONS_VERSION}"
TOKENS_PER_ITEM = 30         # one bill of the closed list
TOKENS_PER_LLM_CALL = 5_500  # the prompt, the answer, and the thinking
TOKENS_PER_ROW_CALL = 6_000  # about 100 rows of one year, for one bill


def prompt_versions() -> list[str]:
    found = [p.stem for p in PROMPTS.glob("pdf_v*.md") if re.fullmatch(r"pdf_v\d+", p.stem)]
    return sorted(found, key=lambda v: int(v[len("pdf_v"):]))


def select(conn, ids: list[int]) -> list[int]:
    """The bill debates of ids that have at least one turn. An empty list gives none."""
    return list(conn.execute(text("""
        SELECT d.id FROM debates d
        WHERE d.debate_type = ANY(:types) AND d.debate_date IS NOT NULL AND d.id = ANY(:ids)
          AND EXISTS (SELECT 1 FROM turns t WHERE t.debate_id = d.id)
        ORDER BY d.debate_date, d.id"""), {"types": list(be.BILL_TYPES), "ids": ids}).scalars())


def uncorrected(conn, ids: list[int]) -> list[int]:
    return list(conn.execute(text("SELECT id FROM debates WHERE id = ANY(:ids) AND source = 'uncorrected'"),
                             {"ids": ids}).scalars())


def picked(conn) -> set[int]:
    """The debates with a stored answer of this step."""
    return set(conn.execute(text(
        r"SELECT debate_id FROM bill_extractions WHERE prompt_version LIKE 'pdf\_v%'")).scalars())


def estimate(inputs: list[dict], rows: bool) -> int:
    """The tokens of the LLM and of the decision model, with about two bills in each debate. rows: with the calls that find
    the bills row."""
    total = 0
    for d in inputs:
        words, items = len(d["input"].split()), len(d["items"])
        llm = words * 2 + items * TOKENS_PER_ITEM + TOKENS_PER_LLM_CALL
        judge = words * 2 + 2 * (items * TOKENS_PER_ITEM + 600)
        total += llm + judge + (2 * TOKENS_PER_ROW_CALL if rows else 0)
    return total


def ask_debate(debate: dict, model: str, system: str, llm_key: str, decision_key: str) -> dict:
    """Steps 2 to 4 for one debate: the answer, the checked bills, the warnings, and the token counts."""
    answer, tokens = generate(model, system, debate["llm_input"], llm_key, bp.SCHEMA)
    bills, warnings = bp.check_answer(answer, debate["input"], debate["items"])
    questions = bp.pick_questions(bills, debate["items"])
    if questions:
        data = dm.decide(debate["input"], questions, decision_key)
        warnings += bp.apply_judgement(bills, data["answers"], debate["items"], KEEP_P)
    if not any(b["kept"] for b in bills):
        warnings.append("no kept bill")
    return {"debate": debate, "answer": answer, "bills": bills, "warnings": warnings, "tokens": tokens}


def find_row(engine, item: dict, loksabha: int, key: str, found: dict) -> tuple[int | None, float | None]:
    """Step 5 for one bill. found keeps the answers of this run, so that one bill of two debates has one call.
    The call to the model runs with no open connection."""
    cache = (item["name"], item["bill_year"], loksabha)
    if cache not in found:
        with engine.connect() as conn:
            options = bp.row_options(conn, item, loksabha)
        if options:
            data = dm.decide(bp.row_state(item), bp.row_question(options), key)
            found[cache] = bp.chosen_row(data["answers"]["row"], options)
        else:
            found[cache] = (None, None)
    return found[cache]


def cell(value) -> str:
    return "-" if value is None else f"{value:.2f}" if isinstance(value, float) else str(value).replace("|", "/")


def review_markdown(records: list[dict], header: str) -> str:
    out = ["# Bills of the uncorrected debates, review", "", header, "",
           "| Debate id | Printed name | Official name | Pick p | Moved p | Row | Row p | Failed checks | Kept |",
           "|---|---|---|---|---|---|---|---|---|"]
    for r in records:
        d = r["debate"]
        if r.get("error"):
            out.append(f"| {d['debate_id']} | (failed call: {cell(r['error'][:80])}) | | | | | | | |")
        elif not r["bills"]:
            out.append(f"| {d['debate_id']} | (no bill: {cell(r['answer'].get('none_reason'))}) | | | | | | | |")
        for b in r.get("bills", []):
            official = b["item"]["name"] if b["item"] else None
            out.append(f"| {d['debate_id']} | {cell(b['printed'])} | {cell(official)} | {cell(b['pick_p'])} | "
                       f"{cell(b['role_p'][0] if b['role_p'] else None)} | {cell(b['bill_id'])} | {cell(b['row_p'])} | "
                       f"{', '.join(b['checks_failed']) or '-'} | {'yes' if b['kept'] else 'no'} |")
    for r in records:
        if not r.get("error"):
            d = r["debate"]
            out += ["", f"## {d['debate_id']}: {d['title']}", "", f"{d['debate_date']}, {len(d['items'])} bills on the list.",
                    ""] + [f"- {w}" for w in r["warnings"]]
            out += ["", "```json", json.dumps(r["answer"], ensure_ascii=False, indent=1), "```"]
    return "\n".join(out) + "\n"


def review_path():
    path, n = RESULTS / f"pick_{date.today().isoformat()}.md", 1
    while path.exists():
        n += 1
        path = RESULTS / f"pick_{date.today().isoformat()}_{n}.md"
    return path


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    scope = ap.add_mutually_exclusive_group(required=True)
    scope.add_argument("--pending", action="store_true",
                       help="the uncorrected bill debates that wait for the stage `bills` in the update job")
    scope.add_argument("--ids", help="a list of debate ids, for example 66462,66466")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--prompt", help="prompt version, for example pdf_v1 (default: the highest version in prompts/)")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--force", action="store_true", help="ask again for a debate that has an answer")
    ap.add_argument("--no-store", action="store_true", help="ask every selected debate for steps 2 to 4, write only the review file")
    ap.add_argument("--dry-run", action="store_true", help="print the counts and a token estimate, call no model")
    ap.add_argument("--max-tokens", type=int, help="the token limit of this run, in place of config/token_limits.toml")
    args = ap.parse_args()
    versions = prompt_versions()
    version = args.prompt or versions[-1]
    if version not in versions:
        ap.error(f"no prompt file for {version}. Known versions: {', '.join(versions)}")

    engine = get_engine()
    with engine.connect() as conn:
        # An empty list selects no debate. It must never fall back to every debate.
        wanted = [int(x) for x in args.ids.split(",")] if args.ids else job_status.pending_debates(conn, "bills")
        ids = select(conn, wanted)
        if not args.no_store:
            source_ok, done = set(uncorrected(conn, ids)), picked(conn)
            ids = [i for i in ids if i in source_ok and (args.force or i not in done)]
        print(f"{len(ids)} debates to ask.", flush=True)
        if not ids:
            return
        bills = bp.load_list(conn)
        if not bills:
            print("ERROR: pipeline.sansad_bills is empty. The debates get no bill. Run load_bill_list.", flush=True)
            return
        starts = bp.term_starts(conn)
        inputs = []
        for i in ids:
            debate = be.build_input(conn, i)
            debate["items"] = bp.closed_list(bills, starts[debate["loksabha"]], date.fromisoformat(debate["debate_date"]))
            debate["llm_input"] = bp.llm_input(debate["input"], debate["items"])
            inputs.append(debate)
    guard.check("pick_bills", estimate(inputs, not args.no_store), args.max_tokens)
    if args.dry_run:
        return

    system = (PROMPTS / f"{version}.md").read_text(encoding="utf-8")
    llm_key, decision_key = api_key(), dm.api_key()
    records = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(ask_debate, d, args.model, system, llm_key, decision_key): d for d in inputs}
        for fut in as_completed(futures):
            try:
                records.append(fut.result())
            except (ApiError, dm.DecisionError, json.JSONDecodeError, KeyError, IndexError) as exc:
                records.append({"debate": futures[fut], "error": f"{type(exc).__name__}: {exc}"})
    records.sort(key=lambda r: r["debate"]["debate_id"])

    found: dict = {}
    for r in records:
        if r.get("error") or args.no_store:
            continue
        debate = r["debate"]
        kept = [b for b in r["bills"] if b["kept"]]
        try:
            for b in kept:
                b["bill_id"], b["row_p"] = find_row(engine, b["item"], debate["loksabha"], decision_key, found)
        except dm.DecisionError as exc:
            r["error"] = f"{type(exc).__name__}: {exc}"
            continue
        with engine.begin() as conn:
            for b in kept:
                if b["bill_id"] is None:
                    b["bill_id"] = bp.new_row(conn, b["item"], debate["loksabha"])
            bp.store(conn, debate, r["answer"], r["bills"], r["warnings"], args.model, version, r["tokens"],
                     JUDGED_BY, be.sha256(debate["llm_input"]))
    for r in records:
        line = r.get("error") or f"{len(r['bills'])} bills, {sum(b['kept'] for b in r['bills'])} kept. {'; '.join(r['warnings'])}"
        print(f"  {be.debate_name(r['debate'])}: {line}", flush=True)
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = review_path()
    path.write_text(review_markdown(records, f"Model `{args.model}`, prompt `{version}`, decision model `{JUDGED_BY}`"
                                             f"{', not stored' if args.no_store else ''}. {len(records)} debates."),
                    encoding="utf-8")
    failed = sum(bool(r.get("error")) for r in records)
    sums = {k: sum((r["tokens"].get(k) or 0) for r in records if "tokens" in r) for k in ("input", "output", "thinking")}
    print(f"LLM tokens: {sums['input']:,} input, {sums['output']:,} output, {sums['thinking']:,} thinking. "
          f"{failed} failed. Review: {path.relative_to(REPO)}", flush=True)
    if failed:
        raise SystemExit(1)   # the update job must not move the debates to the next stage


if __name__ == "__main__":
    main()

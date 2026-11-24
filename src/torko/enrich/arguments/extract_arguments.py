"""Ask an LLM for the arguments of each speech for or against its bill, through the Gemini API.

The input is one pair of a speech and a bill with the stance 'for' or 'against'. The answer lists up to 5 points.
argument_extract.check_answer checks each point against the speech text.
--sample takes random pairs with at least --min-words words, and writes a review file in var/results/arguments/.
A sample can take a pair with an answer, and a stored answer replaces the old one, so use --no-store on a sample.
--all takes each pair with no answer yet, stores each answer, and writes no file. A repeat run asks only new pairs.
--no-store asks the model and stores nothing. --dry-run prints the count and calls no model.

It needs GEMINI_API_KEY. Run from the repo root:

    set -a && source .env && set +a
    python -m torko.enrich.arguments.extract_arguments --sample 20 --min-words 500 --model gemini-flash-lite-latest --no-store
    python -m torko.enrich.arguments.extract_arguments --all --dry-run
"""
from __future__ import annotations

from torko.paths import results
import argparse
import json
import random
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path


from sqlalchemy import text

from torko.enrich.arguments import argument_extract as ae
from torko.db.engine import get_engine
from torko.jobs import guard, status as job_status
from torko.llm.client import ApiError, api_key, generate

TOKENS_PER_WORD = 1.4    # the speech text
TOKENS_PER_PAIR = 3_000  # the prompt, the bill, the answer, and the thinking of the LLM
RESULTS = results("arguments")
MAX_SAMPLE = 20


def review(records: list[dict], model: str, version: str) -> str:
    out = [f"# Arguments review: {model}, prompt {version}, {date.today()}", ""]
    for record in records:
        item = record["item"]
        out += [f"## {item['id']} ({item['words']} words)", "", "```text", item["input"][:1200], "```", ""]
        if "error" in record:
            out += [f"FAILED: {record['error']}", ""]
            continue
        for point in record["points"]:
            out.append(f"- **{point['side']}**: {point['point']}  \n  quote{'' if point['quote_found'] else ' (NOT FOUND)'}: "
                       f"\"{point['quote']}\"")
        out += [f"- warnings: {'; '.join(record['warnings']) or '-'}", f"- tokens: {record['tokens']}", ""]
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--sample", type=int)
    mode.add_argument("--all", action="store_true", help="each pair with no answer yet")
    mode.add_argument("--pending", action="store_true",
                      help="each pair with no answer yet in the debates that wait for the stage `stances` in the update job")
    ap.add_argument("--max-tokens", type=int, help="the token limit of this run, in place of config/token_limits.toml")
    ap.add_argument("--min-words", type=int, default=0)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--model", default="gemini-3.8-flash")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--no-store", action="store_true")
    ap.add_argument("--dry-run", action="store_true", help="print the count, call no model")
    args = ap.parse_args()
    if args.sample is not None and args.sample > MAX_SAMPLE:
        ap.error(f"--sample is {MAX_SAMPLE} or less")
    version = ae.latest_prompt_version()
    system = (ae.PROMPTS / f"{version}.md").read_text(encoding="utf-8")
    engine = get_engine()
    args.all = args.all or args.pending   # the pending pairs are never a sample
    with engine.connect() as conn:
        sql = ae.PENDING_SQL if args.all else ae.PAIRS_SQL
        pairs = [point for point in conn.execute(text(sql)).all() if point.word_count >= args.min_words]
        if args.pending:
            wanted = set(job_status.pending_speech_ids(conn, "stances"))
            pairs = [point for point in pairs if point.speech_id in wanted]
        picked = pairs if args.all else random.Random(args.seed).sample(pairs, args.sample)
        print(f"{'Pairs with no answer' if args.all else 'Sample'}: {len(picked)} pairs, "
              f"{sum(p.word_count for p in picked):,} speech words. Model {args.model}, prompt {version}.", flush=True)
        guard.check("extract_arguments", sum(int(p.word_count * TOKENS_PER_WORD) + TOKENS_PER_PAIR for p in picked),
                    args.max_tokens)
        if args.dry_run or not picked:
            return
        items = [ae.build_input(conn, point.speech_id, point.bill_id, point.stance) for point in picked]
    key = api_key()

    def one(item):
        try:
            answer, tokens = generate(args.model, system, item["input"], key, ae.SCHEMA)
        except (ApiError, json.JSONDecodeError, KeyError, IndexError) as exc:
            return {"item": item, "error": str(exc)}
        speech = item["input"].split("\nSpeech:\n", 1)[-1]
        if not args.no_store:
            with engine.begin() as conn:
                ae.store(conn, item["speech_id"], item["bill_id"], answer, args.model, version, item["input_sha256"], speech)
        points, warnings = ae.check_answer(answer, speech)
        return {"item": item, "answer": answer, "points": points, "warnings": warnings, "tokens": tokens}

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        records = list(pool.map(one, items))
    totals = {k: sum((record.get("tokens") or {}).get(k) or 0 for record in records) for k in ("input", "output", "thinking")}
    ok = [record for record in records if "error" not in record]
    pts = [point for record in ok for point in record["points"]]
    print(f"{len(ok)} of {len(records)} answered, {len(pts)} points, "
          f"{sum(not point['quote_found'] for point in pts)} quotes not found, {sum(not record['points'] for record in ok)} with no point.")
    print(f"Tokens: {totals['input']:,} input, {totals['output']:,} output, {totals['thinking']:,} thinking.")
    failed = [record["item"]["id"] for record in records if "error" in record]
    if failed:
        print(f"Failed, no row written: {', '.join(failed[:20])}")
        if args.all:
            raise SystemExit(1)   # the update job must not move the debates to the next stage
    if args.all:
        return
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / f"review_{args.model}_{version}_{date.today()}.md"
    path.write_text(review(records, args.model, version), encoding="utf-8")
    print(f"Review file: {path}")


if __name__ == "__main__":
    main()

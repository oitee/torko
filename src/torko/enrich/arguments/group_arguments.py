"""Group the argument points of each bill and side (argument_group.py), with direct calls to the Gemini API.

    set -a && source .env && set +a
    python -m torko.enrich.arguments.group_arguments --counts                 # the lists and their sizes, no call
    python -m torko.enrich.arguments.group_arguments --singles                # store the lists with one point, no call
    python -m torko.enrich.arguments.group_arguments --sample 8 --seed 1      # ask the model for 8 lists, write a review file
    python -m torko.enrich.arguments.group_arguments --sample 8 --store       # the same, and store the checked answers
    python -m torko.enrich.arguments.group_arguments --changed --dry-run      # the lists whose points changed, no call
    python -m torko.enrich.arguments.group_arguments --changed                # group each changed list again, and store it

Each list gets the grouping call. A list with argument_group.MERGE_MIN_GROUPS groups or more also gets the
join call, which joins the groups that give the same reason. Only the final groups are stored.

--changed takes each list with no stored groups, and each list whose input (the ordered points) differs from the
input of its stored groups. A list with one point gets no call. Its point is its reason. It writes no file.

A sample takes lists of different sizes: one quarter from each size band. The review file goes to
var/results/arguments/, which git does not track. A refused answer is asked again, at most --tries times.
A list whose grouping or join answer stays refused is not stored.
"""
from __future__ import annotations

import argparse
import json
import random
import time
from pathlib import Path


from sqlalchemy import text

from torko.enrich.arguments import argument_group as ag
from torko.llm.client import ApiError, api_key, generate, model_id
from torko.db.engine import get_engine
from torko.paths import results
from torko.jobs import guard

DEFAULT_MODEL = "gemini-3.8-flash"
TOKENS_PER_POINT = 150   # each point is in the input, and its number is in the answer
TOKENS_PER_LIST = 4_000  # the prompt, the labels, the thinking, and the join call of a long list
RESULTS = results("arguments")
SCHEMA = {"type": "object", "properties": {"groups": {"type": "array", "items": {
    "type": "object", "properties": {"label": {"type": "string"}, "points": {"type": "array", "items": {"type": "integer"}}},
    "required": ["label", "points"]}}}, "required": ["groups"]}
MERGE_SCHEMA = {"type": "object", "properties": {"joins": {"type": "array", "items": {
    "type": "object", "properties": {"groups": {"type": "array", "items": {"type": "integer"}}, "label": {"type": "string"}},
    "required": ["groups", "label"]}}}, "required": ["joins"]}
BANDS = [(2, 10), (11, 40), (41, 100), (101, 10 ** 6)]


def pick_sample(lists: dict, n: int, seed: int) -> list[str]:
    rng = random.Random(seed)
    out = []
    for lo, hi in BANDS:
        keys = sorted(k for k, v in lists.items() if lo <= len(v["ids"]) <= hi)
        rng.shuffle(keys)
        out += keys[:max(1, n // len(BANDS))]
    return out[:n]


def ask(model: str, system: str, body: str, schema: dict, check, key: str, tries: int, name: str):
    """One call, asked again while check() refuses the answer. Returns (checked answer, problems, tokens)."""
    problems: list[str] = []
    for _ in range(tries):
        answer, tokens = generate(model, system, body, key, schema)
        out, problems = check(answer)
        if not problems:
            return out, [], tokens
        print(f"  {name}: refused ({problems[:3]}), ask again", flush=True)
    return [], problems, {}


def group_list(model: str, prompts: dict, v: dict, item: dict, key: str, tries: int) -> tuple[list[dict], list[str], list[dict] | None]:
    """The grouping call, then the join call for a list with many groups. Returns (final groups, problems, joins).
    joins is None when the list got no join call."""
    groups, problems, _ = ask(model, prompts["group"], item["input"], SCHEMA,
                              lambda a: ag.check_answer(a, item["n"]), key, tries, item["id"])
    if problems or len(groups) < ag.MERGE_MIN_GROUPS:
        return groups, problems, None
    body, merge_order = ag.build_merge_input(v["bill"], v["year"], v["side"], groups, item["order"], v["points"])
    joins, problems, _ = ask(model, prompts["merge"], body, MERGE_SCHEMA,
                             lambda a: ag.check_joins(a, len(groups)), key, tries, item["id"] + " joins")
    if problems:
        return [], problems, []
    return ag.apply_joins(groups, merge_order, joins), [], joins


def stored_version(group_version: str, merge_version: str, had_join_call: bool) -> str:
    """The prompt_version of a stored list: both prompts when the list got the join call."""
    return f"{group_version}+{merge_version}" if had_join_call else group_version


def run_changed(eng, lists: dict, prompts: dict, version: str, merge_version: str, args) -> None:
    """Group each changed list again. The old groups of a list stay when its answer is refused."""
    with eng.connect() as conn:
        inputs = {k: ag.make_input(v, ag.load_vectors(conn, v["ids"]) if len(v["ids"]) > 2 else {})
                  for k, v in lists.items()}
        keys = ag.changed_lists(lists, inputs, ag.stored_hashes(conn))
    single = [k for k in keys if inputs[k]["n"] == 1]
    calls = [k for k in keys if inputs[k]["n"] > 1]
    print(f"{len(lists)} lists. Changed: {len(keys)}: {len(single)} with one point (no call), {len(calls)} to ask, "
          f"{sum(inputs[k]['n'] for k in calls)} points. Model {args.model}, prompts {version} and {merge_version}.",
          flush=True)
    guard.check("group_arguments", sum(inputs[k]["n"] * TOKENS_PER_POINT + TOKENS_PER_LIST for k in calls), args.max_tokens)
    if args.dry_run or not keys:
        return
    with eng.begin() as conn:
        for k in single:
            v, item = lists[k], inputs[k]
            ag.store(conn, v["bill_id"], v["side"], item["order"], [{"label": v["points"][item["order"][0]], "points": [1]}],
                     None, version, item["input_sha256"])
    key = api_key()
    stored = failed = 0
    for k in calls:
        v, item = lists[k], inputs[k]
        try:
            groups, problems, joins = group_list(args.model, prompts, v, item, key, args.tries)
        except (ApiError, json.JSONDecodeError, KeyError, IndexError) as exc:
            groups, problems, joins = [], [f"call failed: {exc!r:.200}"], None
        if problems:
            failed += 1
            print(f"{k}: refused, the old groups stay ({problems[:3]})", flush=True)
            continue
        with eng.begin() as conn:
            ag.store(conn, v["bill_id"], v["side"], item["order"], groups, model_id(conn, args.model),
                     stored_version(version, merge_version, joins is not None), item["input_sha256"])
        stored += 1
        print(f"{k}: {item['n']} points -> {len(groups)} groups", flush=True)
    print(f"Stored {len(single)} lists with one point and {stored} asked lists. Refused: {failed}.", flush=True)
    if failed:
        raise SystemExit(1)   # the update job must not move the debates to the next stage


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--counts", action="store_true")
    mode.add_argument("--singles", action="store_true")
    mode.add_argument("--sample", type=int)
    mode.add_argument("--changed", action="store_true", help="the lists whose points changed")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--prompt", default=None, help="grouping prompt version, for example group_v2")
    ap.add_argument("--merge-prompt", default=None, help="join prompt version, for example merge_v1")
    ap.add_argument("--tries", type=int, default=3)
    ap.add_argument("--store", action="store_true")
    ap.add_argument("--dry-run", action="store_true", help="with --changed: print the counts, call no model")
    ap.add_argument("--max-tokens", type=int, help="with --changed: the token limit of this run, in place of "
                                                   "config/token_limits.toml")
    args = ap.parse_args()
    version = args.prompt or ag.latest_prompt_version("group")
    merge_version = args.merge_prompt or ag.latest_prompt_version("merge")
    eng = get_engine()
    with eng.connect() as conn:
        lists = ag.load_lists(conn)
    sizes = sorted(len(entry["ids"]) for entry in lists.values())
    if args.counts:
        print(f"{len(lists)} lists, {sum(sizes)} points, {sum(s == 1 for s in sizes)} with one point, largest {sizes[-1]}")
        return
    if args.singles:
        with eng.begin() as conn:
            n = 0
            for entry in lists.values():
                if len(entry["ids"]) == 1:
                    body = ag.build_input(entry["bill"], entry["year"], entry["side"], [entry["points"][entry["ids"][0]]])
                    ag.store(conn, entry["bill_id"], entry["side"], entry["ids"], [{"label": entry["points"][entry["ids"][0]], "points": [1]}],
                             None, version, ag.input_hash(body))
                    n += 1
        print(f"stored {n} lists with one point")
        return
    prompts = {list_name: (ag.PROMPTS / f"{entry}.md").read_text(encoding="utf-8")
               for list_name, entry in (("group", version), ("merge", merge_version))}
    if args.changed:
        run_changed(eng, lists, prompts, version, merge_version, args)
        return
    if args.sample > 15:
        raise SystemExit("A sample has at most 15 lists. Use --changed for a full run.")
    key = api_key()
    keys = pick_sample(lists, args.sample, args.seed)
    review = []
    with eng.connect() as conn:
        for list_name in keys:
            entry = lists[list_name]
            item = ag.make_input(entry, ag.load_vectors(conn, entry["ids"]))
            started = time.time()
            groups, problems, joins = group_list(args.model, prompts, entry, item, key, args.tries)
            print(f"{list_name}: {item['n']} points -> {len(groups)} groups, {len(joins or [])} joins, "
                  f"{time.time() - started:.0f}s", flush=True)
            review.append({"list": list_name, "bill": f"{entry['bill']}, {entry['year']}", "side": entry["side"], "n": item["n"],
                           "problems": problems, "joins": [join["label"] for join in joins or []],
                           "groups": [{"label": group["label"],
                                       "points": [entry["points"][item["order"][n - 1]] for n in group["points"]]}
                                      for group in groups]})
            if args.store and not problems:
                with eng.begin() as write_conn:
                    ag.store(write_conn, entry["bill_id"], entry["side"], item["order"], groups, model_id(write_conn, args.model),
                             stored_version(version, merge_version, joins is not None), item["input_sha256"])
    RESULTS.mkdir(parents=True, exist_ok=True)
    out = RESULTS / f"groups_{version}_{merge_version}_{args.model}_s{args.seed}.json"
    out.write_text(json.dumps(review, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"review file: {out}")


if __name__ == "__main__":
    main()

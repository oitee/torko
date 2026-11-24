"""Build a tag list from the keywords that sansad.in gives to each debate.

Each run has a name and its own folder, tags/seed_tags_v1/runs/<name>/. Git ignores that folder. A run never
changes results/seed_tags_v1.tsv, which is the tag list in use.

    source .venv/bin/activate && set -a && source .env && set +a
    python -m torko.enrich.tags.build_seed_tags keywords --run 2026-11                  # database -> tags_raw.tsv, no model
    python -m torko.enrich.tags.build_seed_tags classify --run 2026-11 --dry-run        # print the counts, call no model
    python -m torko.enrich.tags.build_seed_tags classify --run 2026-11                  # LLM: type, domain, description
    python -m torko.enrich.tags.build_seed_tags merge --run 2026-11                     # LLM: join the same-meaning keywords
    python -m torko.enrich.tags.build_seed_tags build --run 2026-11                     # no model: seed_tags.tsv and the checks

`keywords --sample N` keeps only the N most frequent keywords, for a small test. classify and merge skip each
file that has an answer, so a stopped run continues with the same command. A file whose answer fails the checks
after --tries calls gets no answer file, and the command ends with status 1.
"""
from __future__ import annotations

from torko.paths import REPO
import argparse
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = REPO / "tags" / "seed_tags_v1"
DEFAULT_MODEL = "gemini-3.8-flash"
MIN_DEBATES = 2        # a keyword of one debate is not a tag
TYPES = ("topic", "law", "person", "role", "group", "place", "institution", "scheme", "junk")
CLASSIFY_SCHEMA = {"type": "object", "required": ["rows"], "properties": {"rows": {"type": "array", "items": {
    "type": "object", "required": ["tag", "type", "domain", "description", "duplicate_of"],
    "properties": {"tag": {"type": "string"}, "type": {"type": "string", "enum": list(TYPES)},
                   "domain": {"type": "string"}, "description": {"type": "string"},
                   "duplicate_of": {"type": "string"}}}}}}
MERGE_SCHEMA = {"type": "object", "required": ["groups"], "properties": {"groups": {"type": "array", "items": {
    "type": "object", "required": ["tag", "type", "domain", "description", "aliases"],
    "properties": {"tag": {"type": "string"}, "type": {"type": "string", "enum": list(TYPES)},
                   "domain": {"type": "string"}, "description": {"type": "string"},
                   "aliases": {"type": "array", "items": {"type": "string"}}}}}}}
# The prompts describe a tab separated answer, from the time when an offline batch run wrote files. A call through
# the API needs JSON, so each request ends with one of these lines. The fields are the same.
CLASSIFY_ASK = ("Give the answer as JSON, not as tab separated text: the list `rows`, with one object for each "
                "input line, in the same order, with the fields tag, type, domain, description, duplicate_of.")
MERGE_ASK = ("Give the answer as JSON, not as tab separated text: the list `groups`, with one object for each group, "
             "with the fields tag (the canonical name), type, domain, description, and aliases (a list of the other "
             "names, empty when the group holds one tag). Do not give the debate count and do not give a report.")
CHUNK_SIZE = 400       # rows in each stage 1 input file
PACK_SIZE = 350        # largest stage 2 input file, in rows
EDIT_FILES = ("fixes_assembly.tsv", "fixes_types.tsv", "review.tsv")
COLUMNS = ("tag", "type", "subtype", "domain", "description", "aliases", "debate_count")


def read_tsv(path: Path) -> list[list[str]]:
    return [line.split("\t") for line in path.read_text(encoding="utf-8").split("\n") if line]


def norm(name: str) -> str:
    return re.sub(r"\s+", " ", name).strip().casefold()


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


# ---------- stage inputs ----------

def split_chunks(raw: list[list[str]]) -> dict[str, list[str]]:
    lines = ["\t".join(r) for r in raw]
    return {f"chunk_{i // CHUNK_SIZE:02d}": lines[i:i + CHUNK_SIZE] for i in range(0, len(lines), CHUNK_SIZE)}


def pack_merge_input(classified: list[list[str]], counts: dict[str, int]) -> dict[str, list[str]]:
    groups: dict[tuple[str, str], list[list[str]]] = {}
    for tag, typ, domain, desc, hint in classified:
        # A tag that stage 1 respelled has no count and gets "?".
        groups.setdefault((typ, domain), []).append([tag, str(counts.get(tag, "?")), domain, desc, hint])
    files: dict[str, list[str]] = {}
    for typ in dict.fromkeys(t for t, _ in groups):
        ordered = sorted(((k, v) for k, v in groups.items() if k[0] == typ), key=lambda kv: -len(kv[1]))
        bins: list[list] = []
        for key, rows in ordered:
            for b in bins:
                if sum(len(r) for _, r in b) + len(rows) <= PACK_SIZE:
                    b.append((key, rows))
                    break
            else:
                bins.append([(key, rows)])
        for b in bins:
            name = f"{typ}__{slug(b[0][0][1])}" + (f"_plus{len(b) - 1}" if len(b) > 1 else "")
            files[name] = ["\t".join(r) for _, rows in b for r in rows]
    return files


# ---------- assembly ----------

def assemble(merged: list[list[str]], counts: dict[str, int]) -> tuple[list[dict], list[str]]:
    log: list[str] = []
    groups: dict[str, dict] = {}
    for tag, typ, domain, desc, aliases, _count in merged:
        alias_list = [] if aliases == "-" else aliases.split("|")
        if tag in groups:
            log.append(f"same canonical name: {tag!r}, groups joined")
            groups[tag]["aliases"] += alias_list
            groups[tag].update(type=typ, domain=domain, description=desc)
            continue
        groups[tag] = {"tag": tag, "type": typ, "subtype": "", "domain": domain,
                       "description": desc, "aliases": alias_list}

    seen: set[str] = set()
    for g in list(groups.values()):
        kept = []
        for name in g["aliases"]:
            if name in seen or name == g["tag"]:
                log.append(f"double: {name!r} dropped from {g['tag']!r}")
                continue
            seen.add(name)
            kept.append(name)
        g["aliases"] = kept
        if g["tag"] not in seen:
            seen.add(g["tag"])
        elif kept:
            log.append(f"double canonical name: {g['tag']!r} is in an earlier group. Its aliases stay here.")
        else:
            log.append(f"double canonical name: {g['tag']!r} is in an earlier group. Group removed.")
            del groups[g["tag"]]

    for name in counts:
        if name in seen:
            continue
        hit = next((g for g in groups.values() if norm(name) in {norm(n) for n in [g["tag"]] + g["aliases"]}), None)
        if hit:
            hit["aliases"].append(name)
            seen.add(name)
            log.append(f"attached: {name!r} -> {hit['tag']!r}")
        else:
            log.append(f"UNATTACHED: {name!r}")

    # Some sansad.in keywords start or end with a space, for example " Caste Census".
    # The tag name loses the spaces. The source spelling stays as an alias, so the
    # cover check still finds the keyword.
    for g in list(groups.values()):
        clean = g["tag"].strip()
        if clean == g["tag"]:
            continue
        if clean in groups:
            raise SystemExit(f"outer spaces: {g['tag']!r} without its spaces is the name of another group")
        log.append(f"outer spaces removed: {g['tag']!r} -> {clean!r}")
        del groups[g["tag"]]
        g["aliases"].insert(0, g["tag"])
        g["tag"] = clean
        groups[clean] = g
    return list(groups.values()), log


def apply_edit(groups: dict[str, dict], tag: str, field: str, value: str) -> list[str]:
    if field == "todo":
        return []
    if tag not in groups:
        raise SystemExit(f"edit for unknown tag {tag!r} ({field})")
    g = groups[tag]
    if field in ("type", "subtype", "domain", "description"):
        g[field] = value
    elif field == "aliases":
        g["aliases"] = [] if value == "-" else value.split("|")
    elif field == "add_alias":
        g["aliases"].append(value)
    elif field == "rename":
        if value in groups:
            raise SystemExit(f"rename: a group named {value!r} exists already")
        del groups[tag]
        g["aliases"] = [tag] + [a for a in g["aliases"] if a != value]
        g["tag"] = value
        groups[value] = g
    elif field == "merge":
        if value not in groups:
            raise SystemExit(f"merge target {value!r} not found")
        target = groups[value]
        for name in [g["tag"]] + g["aliases"]:
            if name not in target["aliases"] and name != target["tag"]:
                target["aliases"].append(name)
        del groups[tag]
    elif field == "split":
        if value not in g["aliases"]:
            raise SystemExit(f"split: {value!r} is not an alias of {tag!r}")
        if value in groups:
            raise SystemExit(f"split: a group named {value!r} exists already")
        g["aliases"].remove(value)
        groups[value] = {"tag": value, "type": g["type"], "subtype": g["subtype"], "domain": g["domain"],
                         "description": "Meaning not reviewed.", "aliases": []}
    elif field == "drop":
        del groups[tag]
        return [g["tag"]] + g["aliases"]
    else:
        raise SystemExit(f"unknown edit field {field!r} for {tag!r}")
    return []


def finish(groups: list[dict], counts: dict[str, int]) -> list[dict]:
    for g in groups:
        g["debate_count"] = sum(counts.get(n, 0) for n in [g["tag"]] + g["aliases"])
    return sorted(groups, key=lambda g: (-g["debate_count"], g["tag"]))


def check_cover(groups: list[dict], counts: dict[str, int], dropped: frozenset[str] = frozenset()) -> list[str]:
    problems = []
    seen: dict[str, int] = {}
    for n in (n for g in groups for n in [g["tag"]] + g["aliases"] if n in counts):
        seen[n] = seen.get(n, 0) + 1
    problems += [f"keyword in {c} groups: {n!r}" for n, c in seen.items() if c > 1]
    problems += [f"keyword in no group: {n!r}" for n in counts if n not in seen and n not in dropped]
    problems += [f"dropped keyword still in a group: {n!r}" for n in seen if n in dropped]
    total = sum(g["debate_count"] for g in groups)
    expected = sum(c for n, c in counts.items() if n not in dropped)
    if total != expected:
        problems.append(f"debate counts do not balance: {total} != {expected}")
    return problems


def to_row(g: dict) -> str:
    aliases = "|".join(g["aliases"]) or "-"
    return "\t".join([g["tag"], g["type"], g["subtype"], g["domain"], g["description"], aliases, str(g["debate_count"])])


def atlas_json(groups: list[dict]) -> dict:
    """Each name list is sorted and each row holds indexes into the lists."""
    types = sorted({g["type"] for g in groups})
    domains = sorted({g["domain"] for g in groups})
    subs = sorted({g["subtype"] for g in groups})
    return {"types": types, "domains": domains, "subs": subs,
            "rows": [[g["tag"], types.index(g["type"]), domains.index(g["domain"]), g["description"],
                      "|".join(g["aliases"]), g["debate_count"], subs.index(g["subtype"])] for g in groups]}


def write_files(folder: Path, files: dict[str, list[str]], suffix: str = "") -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.iterdir():
        old.unlink()
    for name, lines in files.items():
        (folder / f"{name}{suffix}").write_text("".join(l + "\n" for l in lines), encoding="utf-8")


def domains_of(prompt: str) -> set[str]:
    """The domain names of the classify prompt: the lines of its one code block that holds no tab mark."""
    blocks = re.findall(r"```\n(.*?)```", prompt, flags=re.S)
    block = next(b for b in blocks if "<TAB>" not in b)
    return {line.strip() for line in block.split("\n") if line.strip()}


def clean(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip() or "-"


def check_classified(rows: list[dict], tags: list[str], domains: set[str]) -> tuple[list[list[str]], list[str]]:
    """The answer rows of one chunk as file rows, and the problems. A problem means that the chunk is asked again."""
    problems = []
    if [r["tag"] for r in rows] != tags:
        got = [r["tag"] for r in rows]
        missing, extra = [t for t in tags if t not in got], [t for t in got if t not in tags]
        problems.append(f"the tags are not the input tags in the same order: {len(rows)} rows for {len(tags)} lines, "
                        f"missing {missing[:3]!r}, not in the input {extra[:3]!r}")
    for r in rows:
        if r["type"] not in TYPES:
            problems.append(f"unknown type {r['type']!r} for {r['tag']!r}")
        if r["domain"] != "-" and r["domain"] not in domains:
            problems.append(f"unknown domain {r['domain']!r} for {r['tag']!r}")
    return [[r["tag"], r["type"], r["domain"], clean(r["description"]), clean(r["duplicate_of"])] for r in rows], problems


def check_merged(groups: list[dict], tags: list[str], counts: dict[str, int], domains: set[str]) -> tuple[list[list[str]], list[str]]:
    """The answer groups of one pack as file rows, and the problems. Each input tag must be in exactly one group."""
    problems, seen = [], []
    for g in groups:
        seen += [g["tag"]] + list(g["aliases"])
        if g["type"] not in TYPES:
            problems.append(f"unknown type {g['type']!r} for {g['tag']!r}")
        if g["domain"] != "-" and g["domain"] not in domains:
            problems.append(f"unknown domain {g['domain']!r} for {g['tag']!r}")
    twice = sorted({n for n in seen if seen.count(n) > 1})
    missing, extra = [t for t in tags if t not in seen], [n for n in seen if n not in set(tags)]
    if twice:
        problems.append(f"in two groups: {twice[:3]!r}")
    if missing:
        problems.append(f"{len(missing)} input tags in no group: {missing[:3]!r}")
    if extra:
        problems.append(f"{len(extra)} names that are not input tags: {extra[:3]!r}")
    rows = [[g["tag"], g["type"], g["domain"], clean(g["description"]), "|".join(g["aliases"]) or "-",
             str(sum(counts.get(n, 0) for n in [g["tag"]] + list(g["aliases"])))] for g in groups]
    return rows, problems


def read_counts(run: Path) -> tuple[list[list[str]], dict[str, int]]:
    path = run / "tags_raw.tsv"
    if not path.exists():
        raise SystemExit(f"{path} does not exist. Run the step `keywords` first.")
    raw = read_tsv(path)
    return raw, {tag: int(n) for tag, n in raw}


def ask_files(todo: dict[str, tuple[str, list[str]]], out: Path, check, schema: dict, args) -> int:
    """Ask the LLM for each file of `todo` (name -> request text, input tags) and write the checked answer to
    out/<name>.tsv. Returns the count of files with no good answer."""
    from torko.llm.client import ApiError, api_key, generate
    system = (ROOT / "prompts" / args.prompt).read_text(encoding="utf-8")
    key = api_key()
    out.mkdir(parents=True, exist_ok=True)
    tokens = {"input": 0, "output": 0, "thinking": 0}

    def one(item):
        name, (body, tags) = item
        problems = []
        for _ in range(args.tries):
            try:
                answer, used = generate(args.model, system, body, key, schema)
            except (ApiError, ValueError) as e:
                problems = [str(e)]
                continue
            for k in tokens:
                tokens[k] += used.get(k) or 0
            rows, problems = check(next(iter(answer.values())), tags)
            if not problems:
                (out / f"{name}.tsv").write_text("".join("\t".join(r) + "\n" for r in rows), encoding="utf-8")
                return name, len(rows), []
        return name, 0, problems

    failed = 0
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for name, n, problems in pool.map(one, todo.items()):
            if problems:
                failed += 1
                print(f"  {name}: NO ANSWER after {args.tries} tries. {'; '.join(problems[:3])}", flush=True)
            else:
                print(f"  {name}: {len(todo[name][1])} input lines -> {n} rows", flush=True)
    print(f"model {args.model}, tokens: input {tokens['input']:,}, output {tokens['output']:,}, "
          f"thinking {tokens['thinking']:,}. Files with no answer: {failed}.", flush=True)
    return failed


def pending(files: dict[str, list[str]], out: Path) -> dict[str, list[str]]:
    return {name: lines for name, lines in files.items() if not (out / f"{name}.tsv").exists()}


def step_keywords(args, run: Path) -> None:
    from sqlalchemy import text
    from torko.db.engine import get_engine
    with get_engine().connect() as conn:
        rows = conn.execute(text("""
            SELECT keyword, count(DISTINCT id) AS n FROM debates, unnest(keywords) AS keyword
            WHERE keyword !~ '[\t\n]' AND btrim(keyword) <> ''
            GROUP BY keyword HAVING count(DISTINCT id) >= :lowest ORDER BY n DESC, keyword
        """), {"lowest": MIN_DEBATES}).all()
    if args.sample:
        rows = rows[:args.sample]
    run.mkdir(parents=True, exist_ok=True)
    (run / "tags_raw.tsv").write_text("".join(f"{k}\t{n}\n" for k, n in rows), encoding="utf-8")
    print(f"{len(rows)} keywords with {MIN_DEBATES} or more debates, {sum(n for _, n in rows)} keyword-debate links "
          f"-> {run / 'tags_raw.tsv'}")


def step_classify(args, run: Path) -> None:
    raw, _ = read_counts(run)
    out = run / "llm_classify"
    todo = pending(split_chunks(raw), out)
    words = sum(len(line.split()) for lines in todo.values() for line in lines)
    print(f"classify: {len(raw)} keywords, {len(todo)} chunks with no answer, about {int(words * 1.5):,} input tokens "
          f"of keywords, plus the prompt for each chunk")
    if args.dry_run or not todo:
        return
    domains = domains_of((ROOT / "prompts" / args.prompt).read_text(encoding="utf-8"))
    requests = {name: (CLASSIFY_ASK + "\n\n" + "\n".join(lines), [line.split("\t")[0] for line in lines])
                for name, lines in todo.items()}
    if ask_files(requests, out, lambda rows, tags: check_classified(rows, tags, domains), CLASSIFY_SCHEMA, args):
        sys.exit(1)


def step_merge(args, run: Path) -> None:
    raw, counts = read_counts(run)
    classified = [r for f in sorted((run / "llm_classify").glob("*.tsv")) for r in read_tsv(f)]
    if len(classified) != len(raw):
        raise SystemExit(f"classify is not complete: {len(classified)} rows for {len(raw)} keywords")
    out = run / "llm_merge"
    todo = pending(pack_merge_input(classified, counts), out)
    print(f"merge: {len(classified)} classified keywords, {len(todo)} packs with no answer")
    if args.dry_run or not todo:
        return
    domains = domains_of((ROOT / "prompts" / "classify_v1.md").read_text(encoding="utf-8"))
    requests = {name: (f"{MERGE_ASK}\n\nEach tag of this input has the type `{name.split('__')[0]}`.\n\n" + "\n".join(lines),
                       [line.split("\t")[0] for line in lines]) for name, lines in todo.items()}
    if ask_files(requests, out, lambda groups, tags: check_merged(groups, tags, counts, domains), MERGE_SCHEMA, args):
        sys.exit(1)


def step_build(args, run: Path) -> None:
    raw, counts = read_counts(run)
    merged = [r for f in sorted((run / "llm_merge").glob("*.tsv")) for r in read_tsv(f)]
    if not merged:
        raise SystemExit(f"{run / 'llm_merge'} holds no answer. Run the steps `classify` and `merge` first.")
    groups_list, log = assemble(merged, counts)
    groups = {g["tag"]: g for g in groups_list}
    dropped: set[str] = set()
    # The edit files are optional. A person can add them to the run folder to repair the list.
    for name in EDIT_FILES:
        if not (run / name).exists():
            continue
        rows = read_tsv(run / name)[1:]
        for row in rows:
            tag, field, value = (row + ["", ""])[:3]
            dropped.update(n for n in apply_edit(groups, tag, field, value) if n in counts)
        log.append(f"applied {len(rows)} edits from {name}")
    final = finish(list(groups.values()), counts)

    if dropped:
        log.append(f"dropped {len(dropped)} keywords on purpose: {sorted(dropped)!r}")
    problems = check_cover(final, counts, frozenset(dropped))
    log += problems
    (run / "assembly_log.txt").write_text("".join(l + "\n" for l in log), encoding="utf-8")
    (run / "seed_tags.tsv").write_text(
        "\t".join(COLUMNS) + "\n" + "".join(to_row(g) + "\n" for g in final), encoding="utf-8")

    print(f"{len(raw)} keywords -> {len(final)} tags, {sum(g['debate_count'] for g in final)} keyword-debate links")
    print(f"list: {run / 'seed_tags.tsv'}, log: {run / 'assembly_log.txt'}")
    if problems:
        print(f"{len(problems)} coverage problems. See the log.", file=sys.stderr)
        sys.exit(1)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("step", choices=("keywords", "classify", "merge", "build"))
    ap.add_argument("--run", required=True, help="the name of the run, for example 2026-11. Its folder is runs/<name>/")
    ap.add_argument("--sample", type=int, help="keywords: keep only the N most frequent keywords")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--prompt", help="the prompt file in prompts/ (default: classify_v1.md or merge_v1.md)")
    ap.add_argument("--workers", type=int, default=4, help="API calls at the same time (default 4)")
    ap.add_argument("--tries", type=int, default=3, help="calls for one file before it counts as failed (default 3)")
    ap.add_argument("--dry-run", action="store_true", help="classify and merge: print the counts, call no model")
    args = ap.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", args.run):
        raise SystemExit("--run takes letters, digits, and the marks _ . - only")
    args.prompt = args.prompt or {"classify": "classify_v1.md", "merge": "merge_v1.md"}.get(args.step)
    run = ROOT / "runs" / args.run
    {"keywords": step_keywords, "classify": step_classify, "merge": step_merge, "build": step_build}[args.step](args, run)


if __name__ == "__main__":
    main()

"""New tags from the large subjects with no tag: ask the LLM, keep the review decisions, and build the tag list.

A candidate is a subject with no parent tag, at least --min-speeches speeches, and at least --min-debates debates.
For each candidate, the LLM decides: `new` (a tag of its own, with a name, a type, and a domain), `existing` (one of
the 5 nearest tags means the same thing), `general` (too general to help a reader), or `other` (not a subject).
A person then reviews each answer. The tag list of the source subjects_v1 is built from the decisions `new`.

Steps:
  ask            Ask the LLM about each candidate with no row in pipeline.new_tag_answers, and store the answers.
  recheck        Ask the LLM again about a sample of reviewed subjects, and print the agreement. It writes no table.
  review-export  Write each answer with no decision to a review file outside git.
  review-import  Store the decisions of a filled review file in pipeline.new_tag_decisions.
  describe       Ask the LLM for a description of each new tag with none (pipeline.new_tag_descriptions).
  check          Build the tag list from the tables and print its problems. It writes nothing.

src/torko/enrich/tags/load_tags.py reads the tag list with tag_list(). After a load, embed the new tags, run stage 5 again, and
choose the parents again. The raw answers of a run go to tags/new_tags/runs/<name>/, which git ignores.

    set -a && source .env && set +a
    python -m torko.enrich.tags.build_new_tags ask --dry-run
    python -m torko.enrich.tags.build_new_tags ask --sample 50
    python -m torko.enrich.tags.build_new_tags review-export
    python -m torko.enrich.tags.build_new_tags review-import tags/new_tags/runs/review/open_<date>.tsv --dry-run
    python -m torko.enrich.tags.build_new_tags describe --dry-run
    python -m torko.enrich.tags.build_new_tags check
"""
from __future__ import annotations

from torko.paths import REPO
import argparse
import csv
import random
import zlib
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

ROOT = REPO

from sqlalchemy import text

FOLDER = ROOT / "tags" / "new_tags"
RUNS = FOLDER / "runs"
PROMPT = FOLDER / "prompts" / "new_tag_v1.md"
SEED_FILE = ROOT / "tags" / "seed_tags_v1" / "results" / "seed_tags_v1.tsv"
PLACES_FILE = ROOT / "tags" / "places" / "results" / "place_tags.tsv"
TYPES = {"topic", "institution", "law", "place", "scheme", "group", "role", "person"}
ASK_TYPES = ("topic", "law", "scheme", "institution", "group", "role", "place")
DOMAINS = (
    "Economy, Finance and Taxation", "Elections and Governance", "Industry, Trade and Commerce",
    "Agriculture and Farmers", "Health and Family Welfare", "Law, Justice and Constitution", "Education",
    "Home Affairs and Law and Order", "Labour and Employment", "Culture, Tourism and Sports",
    "Science, Technology and Telecom", "Social Justice and Reservation", "Environment, Forests and Climate",
    "External Affairs", "Energy", "Railways", "Defence", "Food and Public Distribution", "Water and Drinking Water",
    "Urban Development and Housing", "Parliament and Procedure", "Civil Aviation and Shipping", "Rural Development",
    "Roads and Highways", "Disasters and Relief", "Media and Broadcasting", "Women and Children", "Tribal Affairs",
    "Society and Communities")
ASK_DECISIONS = ("new", "existing", "general", "other")
FIELDS = ("decision", "tag", "name", "type", "domain")
N_TAGS = 5
SHOW_NAMES = 10
DESCRIBE_NAMES = 6
BATCH_SUBJECTS = 20
BATCH_DESCRIBE = 40
MAX_ASK = 500
MAX_TEXT = 200
DESCRIBE_VERSION = "describe_v1"
ANSWER_SCHEMA = {"type": "object", "required": ["answers"], "properties": {"answers": {"type": "array", "items": {
    "type": "object", "required": ["subject", "decision", "tag", "name", "type", "domain", "note"],
    "properties": {"subject": {"type": "string"}, "decision": {"type": "string", "enum": list(ASK_DECISIONS)},
                   "tag": {"type": "string"}, "name": {"type": "string"},
                   "type": {"type": "string", "enum": ["", *ASK_TYPES]},
                   "domain": {"type": "string", "enum": ["", *DOMAINS]}, "note": {"type": "string"}}}}}}
SYSTEM = """You write one short description for each tag of a subject list. The tags label speeches in the Lok Sabha, the lower house of India's parliament.
Rules for each description:
- One sentence, at most 20 words, in simple English. No semicolons.
- Say what the thing is, in the Indian context when it is Indian. Do not start with "This tag" or the tag name.
- Write it like a dictionary definition, for example "Building or improving roads and highways." or "Indian political party based in West Bengal." Do not start with "A subject concerning", "A body functioning as", or a similar phrase.
- Fit the type: a law is an act or a bill, a scheme is a government programme, an institution is a body, a group is a group of people, a role is an office.
- Use only facts that you are sure of. When a name is ambiguous, use the example names to choose the meaning.
Return each tag name exactly as given."""
DESCRIBE_SCHEMA = {"type": "object", "required": ["tags"], "properties": {"tags": {"type": "array", "items": {
    "type": "object", "properties": {"tag": {"type": "string"}, "description": {"type": "string"}},
    "required": ["tag", "description"]}}}}
REVIEW_COLUMNS = ["subject_key", "label", "n_speeches", "n_debates", "names", "nearest_tags", "model_decision",
                  "model_tag", "model_name", "model_type", "model_domain", "model_note", "review", "decision", "tag",
                  "name", "type", "domain", "aliases", "reason"]


# The tag list ---------------------------------------------------------------------------------------------------

def read_tsv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f, delimiter="\t"))


def current_decisions(conn) -> list[dict]:
    """The newest decision of each subject."""
    rows = conn.execute(text("""
        SELECT DISTINCT ON (subject_key) subject_key, decision, tag, name, type, domain, aliases, edited, reason
        FROM pipeline.new_tag_decisions ORDER BY subject_key, id DESC""")).all()
    return [dict(r._mapping) for r in rows]


def new_tags(rows: list[dict]) -> tuple[list[dict], list[str]]:
    """One tag for each distinct name of the decisions `new`. Returns the tags and the problems."""
    groups: dict[str, list[dict]] = {}
    for r in rows:
        if r["decision"] == "new":
            groups.setdefault(r["name"].strip().casefold(), []).append(r)
    tags, problems = [], []
    for key, rs in groups.items():
        rs = sorted(rs, key=lambda r: not r["edited"])
        name = rs[0]["name"].strip()
        tag = {"tag": name, "subtype": "", "debate_count": "0", "name_ids": [r["subject_key"] for r in rs]}
        for field in ("type", "domain"):
            edited = {r[field] for r in rs if r["edited"] and r[field]}
            other = {r[field] for r in rs if not r["edited"] and r[field]}
            values = edited or other
            if len(values) > 1:
                problems.append(f"{name!r}: two values for {field}: {sorted(values)}")
            tag[field] = next(iter(sorted(values)), "")
            if not tag[field]:
                problems.append(f"{name!r}: no {field}")
        if tag["type"] and tag["type"] not in TYPES:
            problems.append(f"{name!r}: unknown type {tag['type']!r}")
        aliases = []
        for r in rs:
            for a in (x.strip() for x in (r.get("aliases") or "").split("|") if x.strip()):
                if a.casefold() != key and a not in aliases:
                    aliases.append(a)
        tag["aliases"] = aliases
        tags.append(tag)
    return sorted(tags, key=lambda t: t["tag"].casefold()), problems


def check_domains(tags: list[dict], domains: set[str]) -> list[str]:
    return [f"{t['tag']!r}: unknown domain {t['domain']!r}" for t in tags if t["domain"] and t["domain"] not in domains]


def check_names(tags: list[dict], other_lists: list[dict]) -> list[str]:
    """other_lists: the rows of the other tag lists, with tag and aliases ("a|b" or "-"). A new name must not equal
    one of their names or aliases, after norm, or the loader cannot tell the tags apart."""
    from torko.enrich.tags.link_entities import norm_name
    taken = {}
    for r in other_lists:
        for n in [r["tag"], *([] if r["aliases"] in ("", "-") else r["aliases"].split("|"))]:
            taken.setdefault(norm_name(n), r["tag"])
    return [f"{t['tag']!r}: equals the name or an alias of the tag {taken[norm_name(t['tag'])]!r}"
            for t in tags if norm_name(t["tag"]) in taken]


def descriptions(conn) -> dict[str, str]:
    """The newest description of each tag name."""
    return dict(conn.execute(text("""
        SELECT DISTINCT ON (tag) tag, description FROM pipeline.new_tag_descriptions ORDER BY tag, id DESC""")).all())


def tag_list(conn) -> tuple[list[dict], list[str]]:
    """The rows of the source subjects_v1 for src/torko/enrich/tags/load_tags.py, and the problems. The rows have the form of
    load_tags.parse_rows. A problem means that the list must not load."""
    tags, problems = new_tags(current_decisions(conn))
    desc = descriptions(conn)
    domains = {d for (d,) in conn.execute(text("SELECT DISTINCT domain FROM tags WHERE domain IS NOT NULL"))}
    problems += check_domains(tags, domains)
    problems += check_names(tags, read_tsv(SEED_FILE) + read_tsv(PLACES_FILE))
    problems += [f"{t['tag']!r}: no description" for t in tags if not desc.get(t["tag"])]
    rows = [{"tag": t["tag"], "type": t["type"], "subtype": None, "domain": t["domain"] or None,
             "description": desc.get(t["tag"], ""), "aliases": t["aliases"], "debate_count": int(t["debate_count"])}
            for t in tags]
    return rows, problems


# The subjects and the question ------------------------------------------------------------------------------------

def subject_id(key: str) -> str:
    """A short stable ID of a subject in a request."""
    return f"S{zlib.crc32(key.encode()):08x}"


def candidate_keys(conn, min_speeches: int, min_debates: int) -> list[str]:
    return list(conn.execute(text("""
        SELECT subject_key FROM subjects WHERE parent_tag_id IS NULL AND n_speeches >= :s AND n_debates >= :d
        ORDER BY n_speeches DESC, subject_key"""), {"s": min_speeches, "d": min_debates}).scalars())


def subject_rows(conn, keys: list[str], before: date | None = None) -> list[dict]:
    """The text of each subject for a request: its label, its counts, its names, and its 5 nearest tags.
    before: leave out the new tags (source subjects_v1) made on or after this date, as a reviewer of that date saw
    the list. A subject that is no longer in the table subjects gets its counts from the kept speech items."""
    import numpy as np
    from torko.enrich.subjects.subject_groups import load_vectors
    from torko.enrich.tags.tag_embed import ARMS
    ids_of = {k: [int(x) for x in k.split()] for k in keys}
    all_ids = sorted({i for ids in ids_of.values() for i in ids})
    names = {r.id: (r.name, r.n_speeches) for r in conn.execute(text(
        "SELECT id, name, n_speeches FROM entity_names WHERE id = ANY(:ids)"), {"ids": all_ids})}
    known = {r.subject_key: r for r in conn.execute(text(
        "SELECT subject_key, label, n_speeches, n_debates FROM subjects WHERE subject_key = ANY(:k)"), {"k": keys})}
    mat = load_vectors(conn, all_ids)
    pos = {m: i for i, m in enumerate(all_ids)}
    tags = conn.execute(text("""
        SELECT t.tag, t.type, e.embedding::text FROM tags t JOIN tag_embeddings e ON e.tag_id = t.id AND e.task_type = :t
        WHERE t.status NOT IN ('rejected', 'merged')
          AND NOT (t.source = 'subjects_v1' AND CAST(:before AS date) IS NOT NULL AND t.created_at::date >= :before)"""),
        {"t": ARMS["B"][0], "before": before}).fetchall()
    tag_mat = np.array([np.array(v[1:-1].split(","), dtype=np.float32) for _, _, v in tags])
    tag_mat /= np.linalg.norm(tag_mat, axis=1, keepdims=True)
    out = []
    for k in keys:
        ids = ids_of[k]
        c = mat[[pos[i] for i in ids]].mean(0)
        c /= np.linalg.norm(c)
        dist = 1.0 - tag_mat @ c
        near = np.argsort(dist)[:N_TAGS]
        top = sorted((names[i] for i in ids if i in names), key=lambda x: (-x[1], x[0]))
        if k in known:
            label, ns, nd = known[k].label, known[k].n_speeches, known[k].n_debates
        else:
            label = top[0][0] if top else ""
            ns, nd = conn.execute(text("""
                SELECT count(DISTINCT i.speech_id), count(DISTINCT s.debate_id) FROM speech_items i
                JOIN speeches s ON s.id = i.speech_id WHERE i.kept AND i.entity_name_id = ANY(:ids)"""),
                {"ids": ids}).one()
        shown = "; ".join(f"{n} ({c})" for n, c in top[:SHOW_NAMES])
        if len(top) > SHOW_NAMES:
            shown += f"; (+{len(top) - SHOW_NAMES} more)"
        out.append({"subject_key": k, "label": label, "n_names": len(ids), "n_speeches": ns, "n_debates": nd,
                    "names": shown, "nearest": [(tags[i][0], tags[i][1], round(float(dist[i]), 2)) for i in near]})
    return out


def nearest_text(s: dict) -> str:
    return "; ".join(f"{t} ({ty}, {d})" for t, ty, d in s["nearest"])


def subject_block(s: dict) -> str:
    sid = subject_id(s["subject_key"])
    return (f"<<<SUBJECT {sid}>>>\nlabel: {s['label']}\nspeeches: {s['n_speeches']}, debates: {s['n_debates']}\n"
            f"names: {s['names']}\nnearest tags: {nearest_text(s)}\n<<<END {sid}>>>\n")


def check_answers(answers: list[dict], subjects: list[dict]) -> tuple[list[dict], list[str]]:
    """The answer rows of one request, and the problems. A problem means that the request is asked again."""
    ids = [subject_id(s["subject_key"]) for s in subjects]
    near = {subject_id(s["subject_key"]): {t for t, _, _ in s["nearest"]} for s in subjects}
    problems = []
    if [a.get("subject") for a in answers] != ids:
        problems.append(f"the subjects are not the subjects of the request in the same order: {len(answers)} "
                        f"answers for {len(ids)} subjects")
    rows = []
    for a in answers:
        sid, d = a.get("subject"), a.get("decision")
        if d not in ASK_DECISIONS:
            problems.append(f"unknown decision {d!r} for {sid!r}")
            continue
        row = {"subject": sid, "decision": d, "tag": None, "name": None, "type": None, "domain": None,
               "note": (a.get("note") or "").strip() or None}
        if d == "existing":
            if a.get("tag") not in near.get(sid, set()):
                problems.append(f"the tag {a.get('tag')!r} of {sid!r} is not one of its nearest tags")
            row["tag"] = a.get("tag")
        if d == "new":
            name = (a.get("name") or "").strip()
            if not name or len(name) > MAX_TEXT or "\t" in name:
                problems.append(f"the new name of {sid!r} is empty, too long, or holds a tab")
            if a.get("type") not in ASK_TYPES or a.get("domain") not in DOMAINS:
                problems.append(f"the new tag of {sid!r} has no valid type or domain")
            row.update(name=name, type=a.get("type"), domain=a.get("domain"))
        if row["note"] and (len(row["note"]) > MAX_TEXT or "\t" in row["note"] or "\n" in row["note"]):
            problems.append(f"the note of {sid!r} is too long or holds a tab or a line break")
        rows.append(row)
    return rows, problems


def ask(subjects: list[dict], run: Path, model: str, workers: int, prompt: Path = PROMPT) -> tuple[dict, dict, int]:
    """Ask each subject with no line in the answer file of the run. Returns (answers by ID, tokens, failed count)."""
    from torko.enrich.subjects.subject_pair_ask import batches, llm_batches, read_done
    out = run / "answers.jsonl"
    done = read_done(out, key="subject")
    todo = [s for s in subjects if subject_id(s["subject_key"]) not in done]
    failed, tokens = llm_batches(
        batches(todo, BATCH_SUBJECTS), out, model, prompt.read_text(encoding="utf-8"), ANSWER_SCHEMA, "answers",
        lambda batch: "\n".join(subject_block(s) for s in batch),
        lambda answers, batch: check_answers(answers, batch), {"model": model, "prompt": prompt.stem}, workers)
    for batch, problems in failed[:5]:
        print(f"  NO ANSWER for {len(batch)} subjects: {'; '.join(problems[:2])}", flush=True)
    print(f"model {model}. Tokens: input {tokens['input']:,}, output {tokens['output']:,}, "
          f"thinking {tokens['thinking']:,}", flush=True)
    return read_done(out, key="subject"), tokens, sum(len(b) for b, _ in failed)


def answered_keys(conn) -> set[str]:
    return set(conn.execute(text("SELECT DISTINCT subject_key FROM pipeline.new_tag_answers")).scalars())


def cmd_ask(args) -> None:
    from torko.db.engine import get_engine
    from torko.llm.client import model_id
    engine = get_engine()
    with engine.connect() as conn:
        keys = candidate_keys(conn, args.min_speeches, args.min_debates)
        have = answered_keys(conn)
        todo = [k for k in keys if k not in have]
        if args.sample:
            todo = random.Random(args.seed).sample(todo, min(args.sample, len(todo)))
        print(f"candidates {len(keys)}, with an answer {len(keys) - len([k for k in keys if k not in have])}, "
              f"to ask {len(todo)}", flush=True)
        if args.dry_run or not todo:
            return
        if len(todo) > args.max:
            raise SystemExit(f"stopped: {len(todo)} subjects is more than --max {args.max}")
        subjects = subject_rows(conn, todo)
    got, _, failed = ask(subjects, RUNS / (args.run or f"ask_{date.today()}"), args.model, args.workers, args.prompt)
    with engine.begin() as conn:
        mid = model_id(conn, args.model)
        have = answered_keys(conn)
        rows = [dict(got[subject_id(k)], subject_key=k) for k in todo if subject_id(k) in got and k not in have]
        if rows:
            conn.execute(text("""
                INSERT INTO pipeline.new_tag_answers (subject_key, decision, tag, name, type, domain, note, model_id,
                                                      prompt_version)
                VALUES (:subject_key, :decision, :tag, :name, :type, :domain, :note, :m, :v)"""),
                [dict(r, m=mid, v=args.prompt.stem) for r in rows])
    print(f"stored {len(rows)} answers: {dict(Counter(r['decision'] for r in rows))}. No answer: {failed}.")


def cmd_recheck(args) -> None:
    """A sample of the subjects with an imported answer and a decision, the same count of each final decision.
    Each subject sees the tag list of the date of its old answer."""
    from torko.db.engine import get_engine
    with get_engine().connect() as conn:
        rows = conn.execute(text("""
            SELECT a.subject_key, a.created_at::date AS asked, d.decision, d.tag, d.name
            FROM pipeline.new_tag_answers a
            JOIN (SELECT DISTINCT ON (subject_key) subject_key, decision, tag, name FROM pipeline.new_tag_decisions
                  ORDER BY subject_key, id DESC) d USING (subject_key)
            WHERE a.prompt_version = :of ORDER BY a.subject_key"""), {"of": args.of}).all()
        rng = random.Random(args.seed)
        by = defaultdict(list)
        for r in rows:
            by[r.decision].append(r)
        per = max(1, args.sample // len(by))
        sample = [r for d in sorted(by) for r in rng.sample(by[d], min(per, len(by[d])))]
        print(f"reviewed subjects of {args.of}: {len(rows)} {dict(Counter(r.decision for r in rows))}. "
              f"Sample: {len(sample)}", flush=True)
        if args.dry_run:
            return
        subjects = []
        for asked in sorted({r.asked for r in sample}):
            subjects += subject_rows(conn, [r.subject_key for r in sample if r.asked == asked], before=asked)
    got, _, _ = ask(subjects, RUNS / (args.run or f"recheck_{date.today()}"), args.model, args.workers, args.prompt)
    table = Counter()
    for r in sample:
        n = got.get(subject_id(r.subject_key))
        if n:
            table[(r.decision, n["decision"])] += 1
    finals = sorted({d for d, _ in table})
    print(f"equal decisions: {sum(v for (a, b), v in table.items() if a == b)} of {sum(table.values())}")
    print("review \\ new".ljust(14) + "".join(d.ljust(10) for d in ASK_DECISIONS))
    for a in finals:
        print(a.ljust(14) + "".join(str(table[(a, b)]).ljust(10) for b in ASK_DECISIONS))
    for r in sample:
        n = got.get(subject_id(r.subject_key))
        if not n:
            continue
        old = r.name if r.decision == "new" else r.tag if r.decision == "existing" else ""
        new = n["name"] if n["decision"] == "new" else n["tag"] if n["decision"] == "existing" else ""
        if (r.decision, old) != (n["decision"], new):
            print(f"  {r.subject_key[:40]}: review {r.decision} {old or ''} | new {n['decision']} {new or ''}"
                  f" | {n.get('note') or ''}")


# The review -------------------------------------------------------------------------------------------------------

def open_answers(conn) -> list[dict]:
    """The newest answer of each subject that has no decision."""
    return [dict(r._mapping) for r in conn.execute(text("""
        SELECT DISTINCT ON (a.subject_key) a.subject_key, a.decision, a.tag, a.name, a.type, a.domain, a.note
        FROM pipeline.new_tag_answers a
        WHERE NOT EXISTS (SELECT 1 FROM pipeline.new_tag_decisions d WHERE d.subject_key = a.subject_key)
          AND a.decision <> 'disputed'
        ORDER BY a.subject_key, a.id DESC"""))]


def cmd_review_export(args) -> None:
    from torko.db.engine import get_engine
    with get_engine().connect() as conn:
        todo = open_answers(conn)
        info = {s["subject_key"]: s for s in subject_rows(conn, [a["subject_key"] for a in todo])} if todo else {}
    out = args.out or RUNS / "review" / f"open_{date.today()}.tsv"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=REVIEW_COLUMNS, delimiter="\t")
        w.writeheader()
        for a in sorted(todo, key=lambda a: -info[a["subject_key"]]["n_speeches"]):
            s = info[a["subject_key"]]
            w.writerow({"subject_key": a["subject_key"], "label": s["label"], "n_speeches": s["n_speeches"],
                        "n_debates": s["n_debates"], "names": s["names"], "nearest_tags": nearest_text(s),
                        **{f"model_{f}": a[f] or "" for f in (*FIELDS, "note")},
                        **{f: a[f] or "" for f in FIELDS}})
    print(f"open answers: {len(todo)}. Written: {out}")
    print("For each line, write ok, edit, or no in the column review. For edit, change the columns decision, tag, "
          "name, type, domain, or aliases. A line with an empty review stays open.")


def review_rows(rows: list[dict]) -> tuple[list[dict], list[str]]:
    """The decision rows of a filled review file, and the problems. A line with no review is skipped."""
    out, problems = [], []
    for n, r in enumerate(rows, 2):
        mark = (r.get("review") or "").strip()
        if not mark:
            continue
        if mark not in ("ok", "edit", "no"):
            problems.append(f"line {n}: the review {mark!r} is not ok, edit, or no")
            continue
        row = {f: (r.get(f) or "").strip() or None for f in (*FIELDS, "aliases", "reason")}
        row["subject_key"] = (r.get("subject_key") or "").strip()
        if mark == "no":
            row.update(decision="no", tag=None, name=None, type=None, domain=None, aliases=None)
        row["edited"] = mark == "no" or any(row[f] != ((r.get(f"model_{f}") or "").strip() or None) for f in FIELDS)
        out.append(row)
    return out, problems


def check_decision(row: dict, tags: set[str]) -> list[str]:
    who = row["subject_key"][:40]
    d = row["decision"]
    if d not in (*ASK_DECISIONS, "no"):
        return [f"{who}: unknown decision {d!r}"]
    problems = []
    if d == "existing" and row["tag"] not in tags:
        problems.append(f"{who}: the tag {row['tag']!r} is not in the table tags")
    if d == "new" and (not row["name"] or row["type"] not in TYPES):
        problems.append(f"{who}: a new tag needs a name and a known type")
    return problems


def cmd_review_import(args) -> None:
    from torko.db.engine import get_engine
    with args.file.open(encoding="utf-8", newline="") as f:
        rows, problems = review_rows(list(csv.DictReader(f, delimiter="\t")))
    with get_engine().begin() as conn:
        tags = set(conn.execute(text("SELECT tag FROM tags WHERE status <> 'merged'")).scalars())
        problems += [p for r in rows for p in check_decision(r, tags)]
        if problems:
            for p in problems[:20]:
                print(f"  PROBLEM: {p}")
            raise SystemExit("stopped before any write")
        if rows:
            conn.execute(text("""
                INSERT INTO pipeline.new_tag_decisions (subject_key, decision, tag, name, type, domain, aliases,
                                                        edited, reason)
                VALUES (:subject_key, :decision, :tag, :name, :type, :domain, :aliases, :edited, :reason)"""), rows)
        tag_rows, list_problems = tag_list(conn)
        list_problems = [p for p in list_problems if not p.endswith("no description")]
        if list_problems:
            for p in list_problems[:20]:
                print(f"  PROBLEM: {p}")
            raise SystemExit("stopped, nothing written: the tag list has problems")
        print(f"decisions in the file {len(rows)}: {dict(Counter(r['decision'] for r in rows))}. "
              f"New tags in the list now {len(tag_rows)}.")
        if args.dry_run:
            conn.rollback()
            print("dry run: nothing written")
        else:
            print("Next: python -m torko.enrich.tags.build_new_tags describe --dry-run")


# The descriptions -------------------------------------------------------------------------------------------------

def check_descriptions(answer: list[dict], names: list[str]) -> tuple[dict[str, str], list[str]]:
    """The descriptions of one request, by tag name, and the problems. Each tag must get one description."""
    got = {a.get("tag"): " ".join((a.get("description") or "").split()) for a in answer}
    problems = [f"no description for {n!r}" for n in names if not got.get(n)]
    problems += [f"the description of {n!r} is too long or holds a tab" for n in names
                 if len(got.get(n) or "") > MAX_TEXT or "\t" in (got.get(n) or "")]
    return {n: got[n] for n in names if got.get(n)}, problems


def cmd_describe(args) -> None:
    from torko.db.engine import get_engine
    from torko.llm.client import api_key, generate, model_id
    engine = get_engine()
    with engine.connect() as conn:
        rows, _ = tag_list(conn)
        todo = [r for r in rows if not r["description"]]
        print(f"{len(rows)} new tags, {len(todo)} without a description", flush=True)
        if args.dry_run or not todo:
            return
        keys = {t["tag"]: t["name_ids"] for t in new_tags(current_decisions(conn))[0]}
        ex = {}
        for r in todo:
            ids = sorted({int(x) for k in keys[r["tag"]] for x in k.split()})
            ex[r["tag"]] = conn.execute(text("""SELECT name FROM entity_names WHERE id = ANY(:ids)
                ORDER BY n_speeches DESC LIMIT :n"""), {"ids": ids, "n": DESCRIBE_NAMES}).scalars().all()
    key = api_key()
    for i in range(0, len(todo), BATCH_DESCRIBE):
        batch = todo[i:i + BATCH_DESCRIBE]
        body = "\n".join(f"- tag: {r['tag']} | type: {r['type']} | domain: {r['domain']} | example names from "
                         f"speeches: {'; '.join(ex[r['tag']])}" for r in batch)
        answer, tokens = generate(args.model, SYSTEM, body, key, DESCRIBE_SCHEMA)
        got, problems = check_descriptions(answer.get("tags", []), [r["tag"] for r in batch])
        with engine.begin() as conn:
            mid = model_id(conn, args.model)
            if got:
                conn.execute(text("""INSERT INTO pipeline.new_tag_descriptions (tag, description, model_id, prompt_version)
                    VALUES (:t, :d, :m, :v)"""), [{"t": t, "d": d, "m": mid, "v": DESCRIBE_VERSION} for t, d in got.items()])
        print(f"  batch {i // BATCH_DESCRIBE + 1}: {len(got)} described. {'; '.join(problems[:2])} Tokens {tokens}",
              flush=True)


def cmd_check(args) -> None:
    from torko.db.engine import get_engine
    with get_engine().connect() as conn:
        rows, problems = tag_list(conn)
    for p in problems:
        print("  problem:", p)
    print(f"{len(rows)} new tags, {len(problems)} problems")


def main() -> None:
    from torko.enrich.subjects.subject_pair_ask import DEFAULT_LLM
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("ask", "recheck"):
        p = sub.add_parser(name)
        p.add_argument("--dry-run", action="store_true", help="print the counts and call no model")
        p.add_argument("--sample", type=int, default=0 if name == "ask" else 40)
        p.add_argument("--seed", type=int, default=30)
        p.add_argument("--model", default=DEFAULT_LLM)
        p.add_argument("--workers", type=int, default=4)
        p.add_argument("--run", help="the name of the run folder")
        p.add_argument("--prompt", type=Path, default=PROMPT)
    sub.choices["ask"].add_argument("--min-speeches", type=int, default=10)
    sub.choices["ask"].add_argument("--min-debates", type=int, default=3)
    sub.choices["ask"].add_argument("--max", type=int, default=MAX_ASK)
    sub.choices["recheck"].add_argument("--of", default="job_folder", help="the prompt version of the stored answers")
    p = sub.add_parser("review-export")
    p.add_argument("--out", type=Path)
    p = sub.add_parser("review-import")
    p.add_argument("file", type=Path)
    p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("describe")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--model", default=DEFAULT_LLM)
    sub.add_parser("check")
    args = ap.parse_args()
    {"ask": cmd_ask, "recheck": cmd_recheck, "review-export": cmd_review_export, "review-import": cmd_review_import,
     "describe": cmd_describe, "check": cmd_check}[args.cmd](args)


if __name__ == "__main__":
    main()

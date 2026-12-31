"""The stage of each debate in the daily update job, and the runs of the job.

Example. Run 12 fetches 40 debates and fails at the summaries. The next night, run 13 fetches 5 more debates.
The 40 debates of run 12 are still at the stage "named", so the summary step of run 13 selects all 45 debates.

The rules:
- A debate gets a row when it arrives after the first run of the job started. Older debates have no row, so no
  step of the job selects them.
- Each step works on the debates at the stage before its own. The steps of the stage "summarised" work on the
  debates at "named". The option `--pending` of each step reads this list.
- When all steps of a stage end with no error, `advance` moves those debates to the stage. A stage with a check
  moves only the debates that pass the check. The others stay, and the next run tries them again.
- A debate with the status `needs review` stays where it is. No step selects it.

Commands, from the repository root, with .env loaded:
    python -m torko.jobs.status start              # a new run; an old run that is still `running` becomes `failed`
    python -m torko.jobs.status register           # give each new debate the stage `fetched`
    python -m torko.jobs.status pending summarised # the count of debates that the summary steps will read
    python -m torko.jobs.status advance summarised # move the complete debates to `summarised`
    python -m torko.jobs.status finish --status done
    python -m torko.jobs.status show
"""
from __future__ import annotations

import argparse
import json

from sqlalchemy import text

from torko.db.engine import get_engine
from torko.llm import usage

STAGES = ("fetched", "parsed", "named", "summarised", "tagged", "bills", "stances", "published")
REVIEW = "needs review"
MIN_WORDS = 50   # a speech with fewer words gets no summary, no tags, and no stance

# For each stage with a check: the debates of :ids that the stage did not complete.
INCOMPLETE = {
    # Each speech of a member with MIN_WORDS or more words has a summary row (a model answer or a fixed stub).
    "summarised": f"""
        SELECT DISTINCT s.debate_id FROM speeches s
        WHERE s.debate_id = ANY(:ids) AND s.person_id IS NOT NULL AND s.word_count >= {MIN_WORDS}
          AND NOT EXISTS (SELECT 1 FROM speech_extractions e WHERE e.speech_id = s.id)""",
}


def previous(stage: str) -> str:
    """The stage that a debate must have before the steps of `stage` work on it."""
    if stage not in STAGES or stage == STAGES[0]:
        raise ValueError(f"no step works toward {stage!r}; the stages after `fetched` are {STAGES[1:]}")
    return STAGES[STAGES.index(stage) - 1]


def start_run(conn) -> int:
    conn.execute(text("UPDATE update_runs SET status = 'failed', finished_at = now() WHERE status = 'running'"))
    return conn.execute(text("INSERT INTO update_runs DEFAULT VALUES RETURNING id")).scalar_one()


def current_run(conn) -> int | None:
    return conn.execute(text("SELECT max(id) FROM update_runs WHERE status = 'running'")).scalar()


def counts(conn) -> dict[str, int]:
    rows = conn.execute(text("SELECT status, count(*) FROM debate_update_status GROUP BY status")).all()
    return {status: n for status, n in rows}


def finish_run(conn, run_id: int, status: str) -> None:
    conn.execute(text("UPDATE update_runs SET status = :s, finished_at = now(), report = CAST(:r AS jsonb) WHERE id = :id"),
                 {"s": status, "r": json.dumps({"stages": counts(conn), "tokens": usage.totals()}), "id": run_id})


def register_new(conn, run_id: int) -> int:
    """Give the stage `fetched` to each debate that arrived after the first run started and has no row yet."""
    return conn.execute(text("""
        INSERT INTO debate_update_status (debate_id, run_id, status)
        SELECT d.id, :run, 'fetched' FROM debates d
        WHERE d.fetched_at >= (SELECT min(started_at) FROM update_runs)
          AND NOT EXISTS (SELECT 1 FROM debate_update_status u WHERE u.debate_id = d.id)"""), {"run": run_id}).rowcount


def pending_debates(conn, stage: str) -> list[int]:
    """The debates that the steps of `stage` work on: the debates at the stage before it."""
    return list(conn.execute(text("SELECT debate_id FROM debate_update_status WHERE status = :s ORDER BY debate_id"),
                             {"s": previous(stage)}).scalars())


def pending_speech_ids(conn, stage: str) -> list[int]:
    """Every speech of the pending debates of `stage`. Each step applies its own rules on top, for example a word count."""
    return list(conn.execute(text("""
        SELECT s.id FROM speeches s JOIN debate_update_status u ON u.debate_id = s.debate_id
        WHERE u.status = :s ORDER BY s.id"""), {"s": previous(stage)}).scalars())


def advance(conn, stage: str) -> tuple[int, list[int]]:
    """Move the pending debates of `stage` to `stage`. Returns the count moved and the debates that the check held."""
    ids = pending_debates(conn, stage)
    held = sorted(conn.execute(text(INCOMPLETE[stage]), {"ids": ids}).scalars()) if stage in INCOMPLETE and ids else []
    held_set = set(held)
    moved = [i for i in ids if i not in held_set]
    if moved:
        conn.execute(text("UPDATE debate_update_status SET status = :to, updated_at = now() "
                          "WHERE debate_id = ANY(:ids) AND status = :from"),
                     {"to": stage, "ids": moved, "from": previous(stage)})
    return len(moved), held


def mark_review(conn, debate_ids: list[int], note: str) -> int:
    return conn.execute(text("UPDATE debate_update_status SET status = :r, note = :n, updated_at = now() "
                             "WHERE debate_id = ANY(:ids)"), {"r": REVIEW, "n": note, "ids": debate_ids}).rowcount


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("start")
    sub.add_parser("register")
    for name in ("pending", "advance"):
        sub.add_parser(name).add_argument("stage", choices=STAGES[1:])
    f = sub.add_parser("finish")
    f.add_argument("--status", choices=("done", "failed"), required=True)
    r = sub.add_parser("review", help="stop debates until a person moves them")
    r.add_argument("debate_ids", type=int, nargs="+")
    r.add_argument("--note", required=True)
    sub.add_parser("show")
    args = ap.parse_args()

    with get_engine().begin() as conn:
        if args.cmd == "start":
            usage.clear()
            print(f"run {start_run(conn)} started", flush=True)
            return
        if args.cmd == "show":
            print(json.dumps({"running": current_run(conn), "stages": counts(conn)}), flush=True)
            return
        if args.cmd == "pending":
            print(f"{len(pending_debates(conn, args.stage))} debates wait for the stage {args.stage}", flush=True)
            return
        if args.cmd == "review":
            print(f"{mark_review(conn, args.debate_ids, args.note)} debates set to `{REVIEW}`", flush=True)
            return
        run = current_run(conn)
        if run is None:
            raise SystemExit("no run is running. Start one first: python -m torko.jobs.status start")
        if args.cmd == "register":
            print(f"run {run}: {register_new(conn, run)} new debates registered at the stage fetched", flush=True)
        elif args.cmd == "advance":
            moved, held = advance(conn, args.stage)
            print(f"run {run}: {moved} debates moved to {args.stage}; {len(held)} held by the check", flush=True)
            if held:
                print(f"  held: {held[:20]}{' ...' if len(held) > 20 else ''}", flush=True)
        elif args.cmd == "finish":
            finish_run(conn, run, args.status)
            print(f"run {run}: {args.status}. Stages: {counts(conn)}", flush=True)
            rows = usage.totals()
            print("\n".join(["tokens of the model calls of this run:", *usage.lines(rows)]) if rows
                  else "no model call in this run", flush=True)


if __name__ == "__main__":
    main()

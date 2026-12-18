"""The report of the PDF path at the end of a daily run. The run email shows the last lines of the log.

    python -m torko.ingest.pdf.report

It prints the mode of the run, the sittings that wait for your review, the days whose last read failed the quality
gate, the days that the job read from hourly PDFs (no Full Day PDF yet), the days that the last fetch could not read,
and the tokens of the PDF path.

The tokens are counted over the answers that store tokens: the summaries, the bill extractions, and the stances.
The tag check and the points store none, so the real cost is higher. The tokens of the versions that were replaced
or rejected come from app.sittings.tokens.
"""
from __future__ import annotations

from datetime import date

from sqlalchemy import text

from torko.db.engine import get_engine
from torko.ingest.pdf import config, corrected, fetch_sittings, retire


def latest_rows(conn) -> list[dict]:
    """The newest version of each day."""
    return [dict(r) for r in conn.execute(text("""
        SELECT DISTINCT ON (term, sitting_date) id, term, session, sitting_date, version, state, full_day,
               jsonb_array_length(files) AS n_files, gate
        FROM sittings ORDER BY term, sitting_date, version DESC""")).mappings()]


def provisional_tokens(conn) -> dict[str, int]:
    live = list(conn.execute(text("SELECT id FROM debates WHERE source = 'uncorrected'")).scalars())
    speeches = retire.speeches_of(conn, live)
    total = retire.tokens(conn, live, speeches)
    for old in conn.execute(text("SELECT tokens FROM sittings WHERE tokens <> '{}'")).scalars():
        total = retire.add_tokens(total, old)
    return total


def fetch_errors() -> list[str]:
    path = fetch_sittings.ERRORS_FILE
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


def report_lines(cfg: config.PdfConfig, rows: list[dict], tokens: dict[str, int] | None,
                 errors: list[str] | None = None, corrected_lines: list[str] | None = None) -> list[str]:
    out = [f"PDF path: {cfg.describe()}"]
    waiting = [r for r in rows if r["state"] == "awaiting_review"]
    out.append(f"sittings that wait for your review: {len(waiting)}"
               + "".join(f"\n  {r['sitting_date']} version {r['version']}: python -m torko.ingest.pdf.review "
                         f"--sitting {r['sitting_date']:%d/%m/%Y}" for r in waiting))
    failed = [r for r in rows if r["state"] == "failed_gate"]
    if failed:
        out.append(f"days whose last read FAILED the quality gate: {len(failed)}"
                   + "".join(f"\n  {r['sitting_date']} version {r['version']}: "
                             f"{'; '.join((r['gate'] or {}).get('reasons', []))}" for r in failed))
    hourly = [r for r in rows if not r["full_day"] and r["state"] not in ("rejected", "replaced")]
    if hourly:
        out.append("days read from hourly PDFs, with no Full Day PDF yet: "
                   + ", ".join(f"{r['sitting_date']} ({r['n_files']} files)" for r in hourly))
    processing = [r for r in rows if r["state"] == "processing"]
    if processing:
        out.append("days whose paid stages are not done: " + ", ".join(str(r["sitting_date"]) for r in processing))
    if corrected_lines:
        swap = "auto" if cfg.corrected_swap else "off, swap by hand: python -m torko.ingest.pdf.corrected --date DD/MM/YYYY"
        out.append(f"corrected text that waits (TORKO_CORRECTED_SWAP {swap}):"
                   + "".join(f"\n  {line}" for line in corrected_lines))
    if errors:
        out.append("ERRORS of the last PDF fetch:" + "".join(f"\n  {e}" for e in errors))
    if tokens is not None:
        out.append("tokens of the PDF path so far (summaries, bills, stances only): "
                   + ", ".join(f"{k} {v:,}" for k, v in sorted(tokens.items())))
    return out


def main() -> None:
    cfg = config.load()
    engine = get_engine()
    with engine.connect() as conn:
        if not conn.execute(text("SELECT to_regclass('app.sittings')")).scalar():
            print(f"PDF path: {cfg.describe()}. The table app.sittings does not exist yet.", flush=True)
            return
        rows = latest_rows(conn)
        tokens = provisional_tokens(conn) if rows else None
    waiting = corrected.status_lines(corrected.read_held(), date.today(), cfg.corrected_wait_days)
    print("\n".join(report_lines(cfg, rows, tokens, fetch_errors() if cfg.reads_pdf else None, waiting)), flush=True)


if __name__ == "__main__":
    main()

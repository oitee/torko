"""Read the Full Day PDF of one sitting and write its sections and turns. It writes files only.

    python -m torko.ingest.pdf.day --date 12/08/2026
    python -m torko.ingest.pdf.day --date 12/08/2026 --term 18 --session 8 --out var/pdf/2026-08-12

The term is 18 when not given. The session comes from sansad.in when not given. The output folder is
var/pdf/<yyyy-mm-dd> when not given:
    pdf/        the Full Day PDF
    day.json    [{"title", "start_page", "turns": [{"label", "text"}]}]
    day.txt     the same as readable text: "## TITLE (page N)" lines, then "LABEL: text" paragraphs
    check.txt   the counts of the read, and the result of the quality gate

A sitting with no Full Day PDF stops the command with a message. The command never reads the hourly PDFs.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from torko.ingest.pdf import files, gate, layout
from torko.paths import VAR


def read_day(pdf: Path) -> tuple[list[dict], dict]:
    """The sections and the counts of one Full Day PDF."""
    sections, stats = layout.build_sections(layout.read_pages(pdf))
    return sections, gate.day_counts(sections, stats)


def day_text(sections: list[dict]) -> str:
    out = []
    for s in sections:
        out.append(f"\n## {s['title']}  (page {s['start_page']})\n\n")
        for t in s["turns"]:
            out.append(f"{t['label']}: {t['text']}\n\n" if t["label"] else f"{t['text']}\n\n")
    return "".join(out)


def write_day(sections: list[dict], counts: dict, out: Path) -> str:
    """Write day.json, day.txt and check.txt. Returns the text of check.txt."""
    out.mkdir(parents=True, exist_ok=True)
    (out / "day.json").write_text(json.dumps(sections, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "day.txt").write_text(day_text(sections), encoding="utf-8")
    reasons = gate.gate(counts)
    check = gate.check_text(counts) + ("quality gate: pass\n" if not reasons
                                       else "quality gate: FAIL: " + "; ".join(reasons) + "\n")
    (out / "check.txt").write_text(check, encoding="utf-8")
    return check


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--date", required=True, help="the sitting day as dd/mm/yyyy")
    ap.add_argument("--term", type=int, default=18)
    ap.add_argument("--session", type=int, help="the session number. Default: ask sansad.in")
    ap.add_argument("--out", help="the output folder. Default: var/pdf/<yyyy-mm-dd>")
    args = ap.parse_args()
    d, m, y = args.date.split("/")
    iso = f"{y}-{m}-{d}"
    session = args.session or files.find_session(args.term, iso)
    if session is None:
        raise SystemExit(f"sansad.in lists no uncorrected sitting on {args.date} in term {args.term}.")
    out = Path(args.out) if args.out else VAR / "pdf" / iso
    try:
        pdf, _ = files.fetch_full_day(args.term, session, args.date, out / "pdf")
    except files.NoFullDay as exc:
        raise SystemExit(f"Not complete: {exc}. The day waits.")
    sections, counts = read_day(pdf)
    print(write_day(sections, counts, out), end="")
    print(f"written to {out}")


if __name__ == "__main__":
    main()

"""The record of the tokens of each model call in one run of the daily job.

Example. The step extract_arguments makes 211 calls: 209 at the half price (tier `flex`) and 2 at the standard price.
Each call adds one line to the file. At the end of the run, src/torko/jobs/status.py adds the lines of each step, tier
and model, prints the sums, and stores them in pipeline.update_runs.report.

The Makefile sets the path of the file in TORKO_LLM_USAGE_FILE. With no such variable, `record` writes nothing.
The vectors are not in the record, because their API gives no token count.
"""
from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path

FILE_VARIABLE = "TORKO_LLM_USAGE_FILE"
KINDS = ("input", "output", "thinking")
_lock = threading.Lock()


def usage_file() -> Path | None:
    value = os.environ.get(FILE_VARIABLE)
    return Path(value) if value else None


def step_name() -> str:
    """The module that runs, for example extract_arguments."""
    spec = getattr(sys.modules.get("__main__"), "__spec__", None)
    return spec.name.rsplit(".", 1)[-1] if spec else "unknown"


def record(model: str, asked: str, answered: str | None, tokens: dict) -> None:
    """Add one call. asked: the price tier of the request. answered: the tier that the API reports, or None."""
    path = usage_file()
    if path is None:
        return
    line = json.dumps({"step": step_name(), "model": model, "asked": asked, "answered": answered,
                       **{k: tokens.get(k) or 0 for k in KINDS}})
    with _lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")


def clear() -> None:
    path = usage_file()
    if path is not None:
        path.unlink(missing_ok=True)


def totals() -> list[dict]:
    """The sums of the file: one row for each step, model, asked tier and answered tier, in the order of the calls."""
    path = usage_file()
    if path is None or not path.exists():
        return []
    out: dict[tuple, dict] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        call = json.loads(line)
        key = tuple(call[k] for k in ("step", "model", "asked", "answered"))
        row = out.setdefault(key, {**dict(zip(("step", "model", "asked", "answered"), key)), "calls": 0,
                                   **dict.fromkeys(KINDS, 0)})
        row["calls"] += 1
        for k in KINDS:
            row[k] += call[k]
    return list(out.values())


def lines(rows: list[dict]) -> list[str]:
    return [f"  {r['step']}, {r['model']}, tier {r['answered'] or r['asked'] + ' (asked, not confirmed by the API)'}: "
            f"{r['calls']} calls, {r['input']:,} input, {r['output']:,} output, {r['thinking']:,} thinking" for r in rows]

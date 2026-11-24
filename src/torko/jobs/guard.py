"""A hard limit on the tokens of each paid step (step 3.2 of the daily job spec).

Example. A bug in a selection chooses 41,955 old names instead of 50 new names. The link step estimates
41,955 x 1,000 tokens, which is far above its limit of 400,000. So it stops before its first call, and the
mistake costs nothing.

Each paid step calls `check` after it counts its work and before its first model call. The limit is the value of
the step in config/token_limits.toml, times the number in the variable TORKO_TOKEN_SCALE (default 1). The option
--max-tokens of a step replaces the limit for one run.
"""
from __future__ import annotations

import os
import tomllib

from torko.paths import CONFIG

LIMITS_FILE = CONFIG / "token_limits.toml"
SCALE_VARIABLE = "TORKO_TOKEN_SCALE"


class OverLimit(SystemExit):
    """The estimate of a step is above its limit. The step made no call."""


def limit(step: str, override: int | None = None) -> int:
    """The token limit of `step` for one run."""
    if override is not None:
        return override
    with open(LIMITS_FILE, "rb") as f:
        limits = tomllib.load(f)["limits"]
    if step not in limits:
        raise KeyError(f"{LIMITS_FILE.name} has no limit for the step {step!r}")
    scale = float(os.environ.get(SCALE_VARIABLE) or 1)
    return int(limits[step] * scale)


def check(step: str, estimate: int, override: int | None = None) -> int:
    """Stop with no call when the estimate is above the limit. Returns the limit, for a step that also counts the
    tokens while it runs."""
    top = limit(step, override)
    print(f"{step}: estimate {estimate:,} tokens, limit {top:,}.", flush=True)
    if estimate > top:
        raise OverLimit(f"STOP before any model call: the estimate of {step} ({estimate:,} tokens) is above its limit "
                        f"({top:,}). If the count is correct, for example on a large backlog, pass --max-tokens or set "
                        f"{SCALE_VARIABLE}. If it is not correct, the selection has a bug.")
    return top

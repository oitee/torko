"""The folders of the repository. Every module reads its file paths from here, not from its own place on disk.

- PROMPTS: the prompt of each LLM step, one file for each version. A prompt file is never edited after its use.
- EVALS: the test sets and the hand-checked samples that measure a step or a model.
- DATA: the hand-made inputs that git keeps, for example the seed tag list.
- CONFIG: settings that a person sets, for example the token limit of each paid step.
- VAR: everything that a run writes, for example review files and raw model answers. Git ignores it.
"""
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]   # src/torko/paths.py -> the repository root
PROMPTS = REPO / "prompts"
EVALS = REPO / "evals"
DATA = REPO / "data"
VAR = REPO / "var"
CONFIG = REPO / "config"


def results(step: str) -> Path:
    """The folder of the review files and reports of one step, for example var/results/bills."""
    return VAR / "results" / step


def runs(step: str) -> Path:
    """The folder of the run folders of one step: raw model answers and review exports, one subfolder for each run."""
    return VAR / "runs" / step

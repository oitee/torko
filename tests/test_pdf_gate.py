"""The quality gate over the counts of a read day (src/torko/ingest/pdf/gate.py)."""
import json
from pathlib import Path

import pytest

from torko.ingest.pdf import gate

DATA = Path(__file__).parent / "data" / "pdf"

GOOD = {"pages": 50, "front_matter_pages": 8, "sections": 40, "turns": 100, "labelled_turns": 99,
        "unlabelled_turns": 1, "words": 10000, "distinct_labels": 50, "dev_mapped": 20000, "dev_unmapped": 0,
        "median_line_gap": 20.1}


def test_the_46_tested_sittings_pass():
    counts = json.loads((DATA / "gate_counts_46_days.json").read_text())
    assert len(counts) == 46
    assert {day: gate.gate(c) for day, c in counts.items() if gate.gate(c)} == {}


def test_the_corrected_pdf_of_13_august_2026_fails():
    """A real PDF that the layout rules cannot read: it has no page header of the uncorrected text."""
    counts = json.loads((DATA / "gate_counts_corrected_2026-08-13.json").read_text())
    assert gate.gate(counts) == ["no section", "0 words, the limit is 50"]


def test_a_good_day_passes():
    assert gate.gate(GOOD) == []


@pytest.mark.parametrize("change, reason", [
    ({"sections": 0}, "no section"),
    ({"front_matter_pages": 144}, "144 pages before the first page header"),   # 1 July 2024 before the fix
    ({"words": 49}, "49 words"),
    ({"turns": 100, "labelled_turns": 89, "unlabelled_turns": 11}, "11 of 100 turns have no label"),
    ({"dev_mapped": 960, "dev_unmapped": 40}, "40 of 1000 Devanagari letters"),
])
def test_each_limit_fails_a_day(change, reason):
    reasons = gate.gate({**GOOD, **change})
    assert len(reasons) == 1 and reasons[0].startswith(reason)


def test_few_turns_with_no_label_pass_even_when_their_share_is_high():
    """19 December 2025: 3 turns, 1 with no label. A short day must not fail."""
    assert gate.gate({**GOOD, "turns": 3, "labelled_turns": 2, "unlabelled_turns": 1, "words": 106}) == []


def test_many_turns_with_no_label_pass_when_their_share_is_low():
    assert gate.gate({**GOOD, "turns": 1000, "labelled_turns": 960, "unlabelled_turns": 40}) == []


def test_a_day_in_english_only_passes():
    assert gate.gate({**GOOD, "dev_mapped": 0, "dev_unmapped": 0}) == []

"""The counts of one read day, and the quality gate over them. Pure functions.

A day that fails the gate gets no paid step. The gate looks for a read that went wrong, not for a bad debate:
    - no section at all, or fewer words than MIN_WORDS: the layout rules found no proceedings
    - more than MAX_UNLABELLED turns with no label, and more than MAX_UNLABELLED_SHARE of the turns:
      the label rules failed, for example after a change of the PDF layout
    - more than MAX_FRONT_MATTER pages before the first page header: the header rule did not find the proceedings
      and skipped them as a cover (1 July 2024: 144 of 276 pages, because the date had dots, not dashes)
    - more than MAX_OTHER_FONT_SHARE of the Devanagari letters in a font other than Utsaah: the glyph table cannot
      read that text, so its Hindi can be wrong

The limits come from the 46 Full Day PDFs of sessions 6, 7 and 8 of term 18 that the tests of 1 December 2026 read:
    - the fewest words: 106 (19 December 2025, a short last day with 3 turns)
    - the most turns with no label: 5 (5 December 2025, 786 turns). The highest share: 1 of 3 (19 December 2025)
      and 4 of 77 (5.2%, 24 July 2026)
    - the most pages before the first page header: 16 (5 and 17 December 2025)
    - the most Devanagari letters in another font: 217 of 30,020 (0.7%, 2 December 2025)
Each limit is far above the worst tested day.
"""
from __future__ import annotations

MIN_WORDS = 50
MAX_UNLABELLED = 10
MAX_UNLABELLED_SHARE = 0.05
MAX_OTHER_FONT_SHARE = 0.03
MAX_FRONT_MATTER = 25


def day_counts(sections: list[dict], stats: dict) -> dict:
    """The counts of a day that the gate and check.txt read."""
    turns = [t for s in sections for t in s["turns"]]
    labelled = [t for t in turns if t["label"]]
    return {
        "pages": stats["pages"],
        "front_matter_pages": stats["front_matter_pages"],
        "sections": len(sections),
        "turns": len(turns),
        "labelled_turns": len(labelled),
        "unlabelled_turns": len(turns) - len(labelled),
        "words": sum(len(t["text"].split()) for t in turns),
        "distinct_labels": len({t["label"] for t in labelled}),
        "dev_mapped": stats["dev_mapped"],
        "dev_unmapped": stats["dev_unmapped"],
        "median_line_gap": stats.get("median_line_gap"),
    }


def gate(counts: dict) -> list[str]:
    """The reasons why the day fails the gate. An empty list means that the day passes."""
    reasons = []
    if counts["sections"] == 0:
        reasons.append("no section")
    if counts["front_matter_pages"] > MAX_FRONT_MATTER:
        reasons.append(f"{counts['front_matter_pages']} pages before the first page header, "
                       f"the limit is {MAX_FRONT_MATTER}")
    if counts["words"] < MIN_WORDS:
        reasons.append(f"{counts['words']} words, the limit is {MIN_WORDS}")
    turns, unlabelled = counts["turns"], counts["unlabelled_turns"]
    if unlabelled > MAX_UNLABELLED and unlabelled > turns * MAX_UNLABELLED_SHARE:
        reasons.append(f"{unlabelled} of {turns} turns have no label")
    dev = counts["dev_mapped"] + counts["dev_unmapped"]
    if dev and counts["dev_unmapped"] > dev * MAX_OTHER_FONT_SHARE:
        reasons.append(f"{counts['dev_unmapped']} of {dev} Devanagari letters are in a font other than Utsaah")
    return reasons


def check_text(counts: dict) -> str:
    """The text of check.txt, in the form of the test scripts of 1 December 2026."""
    dev = counts["dev_mapped"] + counts["dev_unmapped"]
    lines = [
        f"PDF pages read: {counts['pages']} (cover and contents skipped: {counts['front_matter_pages']})",
        f"sections: {counts['sections']}",
        f"turns: {counts['turns']}, with a label: {counts['labelled_turns']}, "
        f"without a label: {counts['unlabelled_turns']}",
        f"words: {counts['words']}",
        f"distinct labels: {counts['distinct_labels']}",
        (f"Devanagari characters read with the Utsaah map: {counts['dev_mapped']}; read from other fonts, "
         f"possibly wrong: {counts['dev_unmapped']} ({counts['dev_unmapped'] / dev:.1%} of all Devanagari)")
        if dev else "no Devanagari",
        f"median gap between lines: {counts['median_line_gap']}",
    ]
    return "\n".join(lines) + "\n"

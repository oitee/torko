"""The glyph table of the Utsaah font: the characters of each glyph number.

The uncorrected PDFs map their Hindi glyphs to wrong Unicode characters. Plain text extraction gives "िे" for "के".
The PDFs embed the font Utsaah with the glyph numbers of the full font. So the glyph number of each character gives
its real characters. The table comes from the cmap and the GSUB tables of the full font.

The table is a data file in git: data/pdf/utsaah_glyphs.json. The font file is not in git. It is on
https://sansad.in/ls/debates/hindiFonts. To build the table again from the font file:

    python -m torko.ingest.pdf.glyphs --font var/pdf_bridge/font/utsaah.ttf

The build needs fontTools: pip install -e '.[pdf-glyphs]'.
"""
from __future__ import annotations

import argparse
import json
from functools import cache
from pathlib import Path

from torko.paths import DATA

TABLE = DATA / "pdf" / "utsaah_glyphs.json"


def build_table(font_path: Path | str) -> dict[int, str]:
    """The characters of each glyph number of the font. A ligature glyph gets the characters of its parts.

    The cmap gives the characters of the base glyphs. The GSUB lookups give the other glyphs: a single substitution
    and an alternate get the characters of their source, a ligature gets the characters of its parts in order.
    The loop runs until no new glyph gets characters.
    """
    from fontTools.ttLib import TTFont   # only the build needs fontTools

    font = TTFont(str(font_path))
    order = font.getGlyphOrder()
    chars: dict[str, str] = {}
    for code, glyph in font.getBestCmap().items():
        chars.setdefault(glyph, chr(code))
    lookups = font["GSUB"].table.LookupList.Lookup

    def subtables(lookup):
        for sub in lookup.SubTable:
            if lookup.LookupType == 7:   # an extension lookup holds the real subtable
                sub = sub.ExtSubTable
            yield getattr(sub, "LookupType", lookup.LookupType), sub

    changed = True
    while changed:
        changed = False
        for lookup in lookups:
            for kind, sub in subtables(lookup):
                if kind == 1:
                    for a, b in sub.mapping.items():
                        if a in chars and b not in chars:
                            chars[b] = chars[a]
                            changed = True
                elif kind == 3:
                    for a, alternates in sub.alternates.items():
                        for b in alternates:
                            if a in chars and b not in chars:
                                chars[b] = chars[a]
                                changed = True
                elif kind == 4:
                    for first, ligatures in sub.ligatures.items():
                        for lig in ligatures:
                            parts = [first] + lig.Component
                            if all(p in chars for p in parts) and lig.LigGlyph not in chars:
                                chars[lig.LigGlyph] = "".join(chars[p] for p in parts)
                                changed = True
    return {order.index(glyph): value for glyph, value in chars.items()}


@cache
def load_table() -> dict[int, str]:
    """The glyph table from data/pdf/utsaah_glyphs.json, with integer glyph numbers."""
    raw = json.loads(TABLE.read_text(encoding="utf-8"))
    return {int(gid): value for gid, value in raw.items()}


def write_table(table: dict[int, str], path: Path = TABLE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {str(gid): table[gid] for gid in sorted(table)}
    path.write_text(json.dumps(data, ensure_ascii=False, indent=0) + "\n", encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser(description="Build data/pdf/utsaah_glyphs.json from the Utsaah font file.")
    ap.add_argument("--font", required=True, help="the path of utsaah.ttf")
    args = ap.parse_args()
    table = build_table(args.font)
    write_table(table)
    print(f"{len(table)} glyphs written to {TABLE}")


if __name__ == "__main__":
    main()

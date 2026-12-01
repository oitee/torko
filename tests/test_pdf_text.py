"""The glyph table of the Utsaah font and the repairs of the Hindi text (src/torko/ingest/pdf/glyphs.py, hindi.py)."""
from pathlib import Path

import pytest

from torko.ingest.pdf import glyphs, hindi
from torko.paths import VAR

FONT = VAR / "pdf_bridge" / "font" / "utsaah.ttf"


def test_the_table_in_git_gives_the_characters_of_known_glyphs():
    table = glyphs.load_table()
    assert len(table) == 673
    assert table[68] == "क"
    assert table[108] == "ि"
    assert table[170] == "र्"
    assert table[165] == "ेर्"     # a ligature glyph gets the characters of its parts
    assert table[171] == "र्ं"


@pytest.mark.skipif(not FONT.exists(), reason="the font file is not in git")
def test_the_table_in_git_is_the_table_that_the_font_file_gives():
    pytest.importorskip("fontTools")
    assert glyphs.build_table(FONT) == glyphs.load_table()


@pytest.mark.parametrize("glyph_order, unicode_order", [
    ("िकताब", "किताब"),     # the vowel sign "ि" comes before its consonant in the glyph order
    ("कमर्", "कर्म"),       # the reph comes after its consonant in the glyph order
])
def test_reorder_puts_the_vowel_sign_and_the_reph_in_unicode_order(glyph_order, unicode_order):
    assert hindi.reorder(glyph_order) == unicode_order


@pytest.mark.parametrize("text, expected", [
    ("क्ष्ष", "क्ष"),             # a repeated part of a conjunct
    ("ग्र्र", "ग्र"),
    ("हत् या", "हत्या"),         # a false space after a half form
    ("अनुच् छेद", "अनुच्छेद"),
    ("पश्चात् कहा", "पश्चात् कहा"),   # a word that really ends in a half mark keeps its space
])
def test_clean_removes_repeated_parts_and_false_spaces_after_a_half_form(text, expected):
    assert hindi.clean(text) == expected


@pytest.mark.parametrize("text, expected", [
    ("कु छ", "कुछ"),          # a narrow glyph of "क" gives a false space
    ("ठाकु र", "ठाकुर"),
    ("के लिए", "के लिए"),     # "के" is a common word, so its space stays
    ("a​b", "ab"),       # a zero-width character goes
])
def test_tidy_removes_the_false_spaces_of_narrow_glyphs_but_not_after_ke(text, expected):
    assert hindi.tidy(text) == expected

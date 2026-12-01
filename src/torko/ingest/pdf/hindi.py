"""The repairs of the Hindi text after the glyph table. Pure functions over strings.

The glyph table gives the characters of each glyph in the order of the glyphs on the page. Three repairs follow:
    reorder  puts the vowel sign "ि" and the reph "र्" back into Unicode order
    clean    removes the repeated parts that the rebuild leaves in conjuncts, and false spaces after a half form
    tidy     removes zero-width characters and the false spaces before a vowel sign and after narrow glyphs
"""
from __future__ import annotations

import re

CONSONANT = "[\u0915-\u0939\u0958-\u095F]"   # क to ह, and क़ to य़
CLUSTER = f"{CONSONANT}\u093C?(?:\u094D{CONSONANT}\u093C?)*"   # nukta and virama as escapes
SIGN = "[ऀ-ःऺ-ॏॢॣ]"

# The words that really end in a half mark. clean keeps the space after them.
END_HALANT = {"तत्पश्चात्", "पश्चात्", "अर्थात्", "समवेत्", "भगवान्", "विद्वान्", "श्रीमान्", "महान्", "किंचित्",
              "यावत्", "सम्राट्", "जगत्", "विराट्", "परिषद्", "संसद्", "राजन्"}

# Some glyphs of "क" and "फ" have a narrow box, so the gap rule puts a false space after them:
# "ठाकु र", "कृ ष्ण", "कु छ", "फू ल", "कै टेगरी", "कें द्र", "सेकं ड", "किं तु", "डेमोक्रे सी".
# These forms are almost never a word by themselves. "के" is a common word, so it is not in the list.
NARROW_K = re.compile("((?:[कफ]|क्र)(?:[ुूृै]|ें|ं|िं|(?<=क्र)े)) "
                      "(?=[ऀ-ॿ])")


def reorder(text: str) -> str:
    """The glyph order puts "ि" before its consonant cluster and the reph after it. Unicode wants the other order."""
    text = re.sub(f"ि({CLUSTER})", r"\1" + "ि", text)
    return re.sub(f"({CLUSTER})([ा-ौंँ]*)र्", "र्" + r"\1\2", text)


def clean(text: str) -> str:
    """Remove the repeated parts of conjuncts ("क्ष्ष" to "क्ष"), and the false space after a half form ("हत् या")."""
    text = re.sub("््+", "्", text)
    text = re.sub("् +्", "्", text)
    prev = None
    while prev != text:
        prev = text
        text = re.sub(f"(्{CONSONANT})\\1", r"\1", text)
    return re.sub(f"([ऀ-ॿ]+्) +(?={CONSONANT})",
                  lambda m: m.group(0) if m.group(1) in END_HALANT else m.group(1), text)


def tidy(text: str) -> str:
    """Remove zero-width characters, the space before a vowel sign ("कु छ"), and the space after a narrow glyph."""
    text = re.sub("[​‌‍﻿]", "", text)
    text = re.sub(f"(?<=[ऀ-ॿ]) +(?={SIGN})", "", text)
    return NARROW_K.sub(r"\1", text).strip()


def repair(text: str) -> str:
    """All three repairs, in order, after the spaces of the line are made single."""
    return tidy(clean(reorder(" ".join(text.split()))))

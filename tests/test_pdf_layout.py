"""The layout rules of the Full Day PDF (src/torko/ingest/pdf/layout.py).

The frozen case: the lines of every page of the Full Day PDF of 12 August 2026, as PyMuPDF and the glyph table gave
them on 1 December 2026, and the sections that the test script of that day made from them. No PDF and no font.
"""
import gzip
import json
from pathlib import Path

from torko.ingest.pdf import layout

DATA = Path(__file__).parent / "data" / "pdf"


def frozen(name):
    with gzip.open(DATA / name, "rt", encoding="utf-8") as f:
        return json.load(f)


def line(text, x=72.0, y=100.0, size=12.0, lead="", all_bold=False):
    return {"text": text, "x": x, "y": y, "size": size, "lead": lead, "all_bold": all_bold}


def page(*lines, header=True):
    head = [line("12-08-2026 RCP Uncorrected / Not for publication 7", y=20.0)] if header else []
    return {"lines": head + list(lines), "dev_mapped": 0, "dev_unmapped": 0}


def test_the_frozen_day_of_12_august_2026_gives_the_same_sections():
    sections, stats = layout.build_sections(frozen("2026-08-12_pages.json.gz"))
    assert sections == frozen("2026-08-12_day.json.gz")
    assert stats["front_matter_pages"] == 8   # the cover and the contents


def test_the_pages_before_the_first_page_header_are_skipped():
    sections, stats = layout.build_sections([
        page(line("CONTENTS", all_bold=True, lead="CONTENTS"), header=False),
        page(line("SHRI A (B): Hello there.", y=100.0)),
    ])
    assert stats["front_matter_pages"] == 1
    assert sections[0]["turns"] == [{"label": "SHRI A (B)", "text": "Hello there."}]


def test_page_headers_and_time_marks_are_removed():
    sections, _ = layout.build_sections([page(
        line("SHRI A (B): First words.", y=100.0),
        line("(1505/RTU/SPS) More words.", y=150.0),
        line("1502 hours", y=200.0),
    )])
    assert sections[0]["turns"][0]["text"] == "First words.\n\nMore words."
    assert sections[0]["turns"][0]["label"] == "SHRI A (B)"


def test_a_bold_line_right_of_the_body_text_is_a_heading():
    assert layout.is_heading(line("सभा पटल पर रखे गए पत्र", x=90.0, all_bold=True, lead="x"))
    assert not layout.is_heading(line("सभा पटल पर रखे गए पत्र", x=72.0, all_bold=True, lead="x"))


def test_a_bold_line_in_english_capitals_is_a_heading():
    assert layout.is_heading(line("PAPERS LAID ON THE TABLE", all_bold=True))


def test_lines_that_look_like_headings_but_are_not():
    assert not layout.is_heading(line("*", x=200.0, all_bold=True))                     # a footnote mark alone
    assert not layout.is_heading(line("TEXT OF CUT MOTIONS", all_bold=True))
    assert not layout.is_heading(line("that the demand be reduced by Rs 100", x=90.0, all_bold=True))
    assert not layout.is_heading(line("यह बहुत जरूरी है।", x=90.0, all_bold=True))     # a Hindi quote in bold
    assert not layout.is_heading(line("PAPERS LAID", all_bold=False))                   # not bold
    # More Devanagari letters than Latin ones: not an English capitals heading
    assert not layout.is_heading(line("NDA सरकार की नीतियों पर", x=72.0, all_bold=True))


def test_a_label_is_the_text_before_a_colon():
    assert layout.find_label(line("HON. CHAIRPERSON: Please sit.")) == ("HON. CHAIRPERSON", "Please sit.")
    bold = "श्री राम (पटना)"
    assert layout.find_label(line(f"{bold}: नमस्कार", lead=bold + ":")) == (bold, "नमस्कार")
    assert layout.find_label(line("श्री जनार्दन मिश्रा (रीवा): पाठ")) == ("श्री जनार्दन मिश्रा (रीवा)", "पाठ")
    assert layout.find_label(line("He said this: and that.")) is None


def test_a_label_over_two_lines_is_joined():
    lines = layout.join_wrapped_labels([
        line("THE MINISTER OF COAL; AND MINISTER OF MINES (SHRI G. KISHAN", y=100.0),
        line("REDDY): Hon. Chairperson, I rise.", y=115.0),
    ])
    assert len(lines) == 1
    assert layout.find_label(lines[0])[0] == "THE MINISTER OF COAL; AND MINISTER OF MINES (SHRI G. KISHAN REDDY)"


def test_a_section_that_starts_with_a_turn_with_no_label_goes_back_into_the_turn_before_it():
    sections = layout.join_inner_headings([
        {"title": "SOME BILL", "start_page": 1, "turns": [{"label": "SHRI A", "text": "Point one."}]},
        {"title": "2. Second point", "start_page": 2, "turns": [{"label": None, "text": "More."}]},
    ])
    assert len(sections) == 1
    assert sections[0]["turns"][0]["text"] == "Point one.\n\n2. Second point\n\nMore."


def test_a_section_whose_heading_names_business_stays_even_with_no_label():
    sections = layout.join_inner_headings([
        {"title": "SOME BILL", "start_page": 1, "turns": [{"label": "SHRI A", "text": "Point one."}]},
        {"title": "PAPERS LAID ON THE TABLE", "start_page": 2, "turns": [{"label": None, "text": "Laid."}]},
    ])
    assert len(sections) == 2


def test_a_re_line_starts_a_section_and_its_label():
    sections, _ = layout.build_sections([page(
        line("Re: Need to build a bridge SHRI X (Y): The bridge is old.", y=100.0, lead="Re:"),
    )])
    assert sections[0]["title"] == "Re: Need to build a bridge"
    assert sections[0]["turns"] == [{"label": "SHRI X (Y)", "text": "The bridge is old."}]


def test_a_page_header_with_dots_in_the_date_starts_the_proceedings():
    """1 July 2024: "01.07.2024 RPS Uncorrected / Not for publication 1". The rule of 2025 wanted dashes, so the read
    took 144 of 276 pages for the cover and lost them."""
    assert layout.PAGE_HEADER.match("01.07.2024 RPS Uncorrected / Not for publication 1")
    assert layout.PAGE_HEADER.match("30-11-2026 RCP Uncorrected / Not for publication 23")
    sections, stats = layout.build_sections([
        {"lines": [line("01.07.2024 RPS Uncorrected / Not for publication 1", y=20.0),
                   line("SHRI A (B): Hello there.", y=100.0)], "dev_mapped": 0, "dev_unmapped": 0}])
    assert stats["front_matter_pages"] == 0
    assert sections[0]["turns"][0]["label"] == "SHRI A (B)"


def test_the_supplement_note_is_not_a_heading():
    """1 July 2024: the note is bold and right of the body text, over two lines. The debate goes on after it."""
    sections, _ = layout.build_sections([page(
        line("MOTION OF THANKS", x=150.0, y=100.0, all_bold=True, lead="MOTION OF THANKS"),
        line("SHRI A (B): First speech.", y=130.0),
        line("(FOR REST OF THE PROCEEDINGS,", x=168.0, y=160.0, all_bold=True, lead="(FOR REST OF THE PROCEEDINGS,"),
        line("PLEASE SEE THE SUPPLEMENT.)", x=175.0, y=175.0, all_bold=True, lead="PLEASE SEE THE SUPPLEMENT.)"),
        line("SHRI C (D): Second speech.", y=205.0),
    )])
    assert [s["title"] for s in sections] == ["MOTION OF THANKS"]
    assert [t["label"] for t in sections[0]["turns"]] == ["SHRI A (B)", "SHRI C (D)"]

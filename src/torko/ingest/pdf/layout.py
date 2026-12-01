"""The layout of the Full Day PDF: lines, labels, headings, sections, and turns.

read_pages reads the PDF with PyMuPDF and gives the lines of each page with their position, size, and bold part.
build_sections reads those lines and gives the sections of the day, each with its turns. build_sections is a pure
function over the lines, so a test can run it on frozen lines with no PDF and no font.

The rules of the layout:
- The Full Day PDF begins with a cover and a table of contents. The proceedings start on the first page that has
  the page header ("30-11-2026 RCP Uncorrected / Not for publication 23", or "01.07.2024 RPS Uncorrected ..." in 2024).
- The page headers, the time marks ("(1200/SNL/MLC)", "1200 बजे", "1601 hours"), and the note "(FOR REST OF THE
  PROCEEDINGS, PLEASE SEE THE SUPPLEMENT.)" are removed.
- A section starts at a bold line with no label that starts right of 85 (body text starts at 72), or at a bold heading
  in English capitals, or at a bold lead such as "STATEMENT RE:", "Re:" or "Title:". A footnote mark alone,
  "TEXT OF ...", cut motions and Hindi bold sentences are not headings.
- A section that starts with a turn with no label goes back into the turn before it, unless its heading names an
  item of business.
- A turn starts at a label before a colon. A Hindi label is bold. An English label is in capitals. A Hindi Rule 377
  label starts with a title word (श्री, डॉ. and others) and ends with ")". A label over two or three lines is joined.
"""
from __future__ import annotations

import re
import statistics
from pathlib import Path
from typing import Iterable

from torko.ingest.pdf import hindi
from torko.ingest.pdf.glyphs import load_table

START_TITLE = "(start of the day)"
DEVANAGARI = re.compile(r"[ऀ-ॿ]")
# "30-11-2026 RCP Uncorrected / Not for publication 23". In 2024 the date has dots: "01.07.2024 RPS Uncorrected".
PAGE_HEADER = re.compile(r"^\d\d[-.]\d\d[-.]\d{4}\b.*Uncorrected", re.I)
# "(1505/RTU/SPS)" and "1502 hours" / "1100 बजे" at the start of a line. The text after them stays.
TIME_CODE = re.compile(r"^\(\d{4}[^)]{0,30}\)\s*")
TIME_MARK = re.compile(r"^\d{4}\s*(?:बजे|hours|hrs\.?)(?=\s|$)\s*")
# An editorial note in the Full Day PDF of 1 July 2024, in bold like a heading, often over two lines.
# The debate goes on after it.
SUPPLEMENT_NOTE = re.compile(r"^\(?\s*FOR (?:THE )?REST OF THE PROCEEDINGS,?(?:\s*PLEASE SEE THE SUPPLEMENT\.?\s*\)?)?$"
                             r"|^PLEASE SEE THE SUPPLEMENT\.?\s*\)?$", re.I)   # one line, or two halves
INTERRUPTION = re.compile(r"^(?:…|\.\.\.)\s*\((?:व्यवधान|Interruptions)\)$")
LABEL_MAX = 160
# A gap wider than this share of the font size, with no space glyph, becomes a space. Most spaces in these PDFs
# are gaps. A test on two days (1 December 2026) against the words of the HTML debates: 0.1 gave the most
# correct Hindi words. 0.05 and 0.15 were a little worse, 0.25 and more lost many spaces.
GAP = 0.1

LABEL_START = re.compile(r"^(?:THE |HON|SHRI|SHRIMATI|DR\.|PROF|ADV|KUMARI|SUSHRI|MR\.|MADAM|SECRETARY|"
                         r"माननीय|श्री|डॉ|प्रो|कुमारी|सुश्री|एडवोकेट|अध्यक्ष|सभापति|महासचिव)")
# Bold leads that end in a colon but start a heading, not a turn: "STATEMENT RE:", "Re:", "Title:".
HEADING_KEY = re.compile(r"^(?:[A-Za-z ]{0,30}\bre|title)$", re.I)
# A member's label starts with one of these words. Used to find a label inside a "Re:" line.
NAME_START = re.compile(r"(?:^|\s)((?:श्रीमती|श्री|डॉ\.|प्रो\.|कुमारी|सुश्री|एडवोकेट|SHRIMATI|SHRI|DR\.|PROF\.|ADV\.|"
                        r"KUMARI|SUSHRI)\s[^:]{2,90}?)\s*:\s*")
# Words of a heading that names an item of business. Such a section is a real debate, even when its first turn has
# no label, and join_inner_headings never joins it back.
BUSINESS_HEADING = re.compile(
    r"BILL|विधेयक|BUDGET|बजट|GRANTS|अनुदान|377|^Re\s*:|STATEMENT|वक्तव्य|DISCUSSION|चर्चा|MOTION|प्रस्ताव|"
    r"लोक महत्व|PUBLIC IMPORTANCE|PAPERS|पत्र|COMMITTEE|समिति|प्रश्न|^\(Q\.|QUESTION|RESOLUTION|संकल्प|"
    r"MESSAGE|संदेश|RULING|विनिर्णय|OBITUARY|निधन|ANNOUNCEMENT|घोषणा|SUBMISSION|निवेदन|ELECTION|निर्वाचन", re.I)


# --- 1. The lines of a page ---------------------------------------------------------------------------------------

def page_lines(page, glyphs: dict[int, str] | None = None) -> tuple[list[dict], int, int]:
    """The lines of one PyMuPDF page in reading order, and the counts of Devanagari characters read with and
    without the Utsaah glyph table.

    Each line is {"text", "x", "y", "size", "lead", "all_bold"}. "lead" is the bold part at the start of the line.
    Text in a font other than Utsaah keeps the characters of the PDF, and its Hindi can be wrong.
    """
    glyphs = load_table() if glyphs is None else glyphs
    lines, cur, last = [], None, None
    dev_mapped = dev_unmapped = 0
    for span in page.get_texttrace():
        if span["type"] != 0 or not span["chars"]:
            continue
        utsaah = "Utsaah" in span["font"]
        bold = "Bold" in span["font"]
        for u, gid, (x, y), bbox in (c[:4] for c in span["chars"]):
            if utsaah and gid < 0:
                continue  # an extra entry with no glyph (onlyoffice PDFs)
            s = " " if u == 32 else (glyphs.get(gid, chr(u)) if utsaah else chr(u))
            if len(s) > 1 and s[0] == "्" and s.endswith("ि"):
                s = "ि"
            if DEVANAGARI.search(s):
                if utsaah:
                    dev_mapped += 1
                else:
                    dev_unmapped += 1
            if last is None or abs(y - last[1]) > 3:
                cur = {"y": y, "x": x, "size": span["size"], "parts": [], "bold": []}
                lines.append(cur)
            elif x - last[2] > span["size"] * GAP and s != " " and cur["parts"] and cur["parts"][-1] != " ":
                cur["parts"].append(" ")
                cur["bold"].append(bold)
            cur["parts"].append(s)
            cur["bold"].append(bold)
            last = (x, y, bbox[2])
    out = []
    for ln in lines:
        text = hindi.repair("".join(ln["parts"]))
        if not text:
            continue
        n = 0
        while n < len(ln["bold"]) and ln["bold"][n]:
            n += 1
        lead = hindi.repair("".join(ln["parts"][:n]))
        out.append({"text": text, "x": ln["x"], "y": ln["y"], "size": ln["size"], "lead": lead,
                    "all_bold": n == len(ln["bold"])})
    return out, dev_mapped, dev_unmapped


def read_pages(pdf: Path, file_index: int = 0) -> list[dict]:
    """The pages of one PDF: [{"lines", "dev_mapped", "dev_unmapped", "file", "page"}].

    "file" is file_index, the place of the PDF in the list of the day. "page" is the page number in the PDF file,
    from 1. The first page of each file starts the search for the page header again (build_sections).
    """
    import pymupdf   # only the read of a real PDF needs PyMuPDF

    glyphs = load_table()
    pages = []
    with pymupdf.open(pdf) as doc:
        for number, page in enumerate(doc, 1):
            lines, dm, du = page_lines(page, glyphs)
            pages.append({"lines": lines, "dev_mapped": dm, "dev_unmapped": du, "file": file_index, "page": number})
    return pages


def read_files(pdfs: list[Path]) -> list[dict]:
    """The pages of the PDF files of one day, in the order of the list: the Full Day PDF, or the hourly PDFs."""
    return [page for i, pdf in enumerate(pdfs) for page in read_pages(pdf, i)]


# --- 2. Labels and headings ---------------------------------------------------------------------------------------

def strip_marks(text: str) -> str:
    text = TIME_CODE.sub("", text)
    return TIME_MARK.sub("", text).strip()


def find_label(line: dict) -> tuple[str, str] | None:
    """A speaker label is the text before a colon near the start of a line. Returns (label, the text after it)."""
    text = line["text"]
    colon = text.find(":")
    if not (0 < colon <= LABEL_MAX):
        return None
    head = text[:colon].strip()
    lead = line["lead"].strip()
    # The bold part must reach the colon, or end just before it.
    if lead and text.startswith(lead[:6]) and len(lead) >= colon - 2:
        return head, text[colon + 1:].strip()
    # English labels are not bold: "HON. CHAIRPERSON:", "SHRI X (Y):". A head in capitals counts on any line.
    if re.search(r"[A-Z]{2}", head) and not re.search(r"[a-z]", head):
        return head, text[colon + 1:].strip()
    # A member's name that is not bold, as in the Hindi Rule 377 matters: "श्री जनार्दन मिश्रा (रीवा): ...".
    if NAME_START.match(text) and head.endswith(")"):
        return head, text[colon + 1:].strip()
    return None


def can_prefix(above: dict, line: dict) -> bool:
    """True when the line above can be the start of the label on this line."""
    t = above["text"]
    if ":" in t or above["x"] > 100 or abs(line.get("y_top", line["y"]) - above["y"]) > line["size"] * 1.6:
        return False
    english = re.search(r"[A-Z]{3}", t) and not re.search(r"[a-z]", t) and not above["all_bold"]
    hindi_bold = above["all_bold"] and re.search(r"[ऀ-ॿ]", t)
    return bool(english or hindi_bold)


def join_wrapped_labels(lines: list[dict]) -> list[dict]:
    """Join a label that wraps to the next line. Its first line has an open bracket and no colon:
    "THE MINISTER OF COAL; AND MINISTER OF MINES (SHRI G. KISHAN" + "REDDY): Hon. Chairperson, ..."."""
    out: list[dict] = []
    for line in lines:
        line = dict(line)
        prev = out[-1] if out else None
        if (prev and ":" not in prev["text"] and prev["text"].count("(") > prev["text"].count(")")
                and 0 < line["text"].find(":") <= LABEL_MAX and ")" in line["text"][:line["text"].find(":")]
                and abs(line["y"] - prev["y"]) < line["size"] * 1.6):
            prev["lead"] = (prev["lead"] + " " + line["lead"]).strip() if prev["all_bold"] else ""
            prev["text"] = prev["text"] + " " + line["text"]
            prev["all_bold"] = prev["all_bold"] and line["all_bold"]
            prev["y_top"] = prev.get("y_top", prev["y"])
            prev["y"] = line["y"]
            line = out.pop()
        # A long label can begin one more line up, with no bracket: "...MINISTRY OF DEVELOPMENT OF NORTH".
        colon = line["text"].find(":")
        while (out and 0 < colon <= LABEL_MAX and ")" in line["text"][:colon]
               and not LABEL_START.match(line["text"]) and can_prefix(out[-1], line)):
            above = out.pop()
            line["lead"] = ((above["lead"] + " " + line["lead"]).strip() if above["all_bold"] and line["lead"]
                            else line["lead"])
            line["text"] = above["text"] + " " + line["text"]
            line["x"] = above["x"]
            line["y_top"] = above.get("y_top", above["y"])
            colon = line["text"].find(":")
        out.append(line)
    return out


def split_heading_line(head: str, rest: str) -> tuple[str, tuple[str, str] | None]:
    """Split "Re: subject SHRI X (Y): text" into the heading and the label with its text."""
    m = next(NAME_START.finditer(rest), None)
    if not m:
        return f"{head}: {rest}".strip(), None
    return f"{head}: {rest[:m.start(1)]}".strip(), (m.group(1).strip(), rest[m.end():].strip())


def is_heading(line: dict) -> bool:
    """A section heading is a bold line with no label, right of the body text, or in English capitals."""
    if not line["all_bold"] or find_label(line):
        return False
    t = line["text"]
    if not re.search(r"[A-Za-zऀ-ॿ]", t):
        return False            # a footnote mark such as "*" alone is not a heading
    if re.match(r"^TEXT OF\b", t) or re.search(
            r"^TOKEN\b|^कि\s|कम किए जाएं|शीर्ष के अन्तर्गत मांग|be reduced by|under the head", t):
        return False            # "TEXT OF CUT MOTIONS", "TEXT OF AMENDMENTS" and the cut motions belong to their debate
    if re.search(r"।|\sहै\b|\sहैं\b", t):
        return False            # a Hindi sentence in bold is a quote inside a speech, not a heading
    # Body text starts at 72. The continued heading of a private members' resolution starts at 93 (12 December 2025).
    # A false heading inside a speech goes back into the speech in join_inner_headings.
    right = line["x"] > 85
    latin, deva = len(re.findall(r"[A-Za-z]", t)), len(re.findall(r"[ऀ-ॿ]", t))
    caps = bool(re.search(r"[A-Z]{3}", t)) and not re.search(r"[a-z]", t) and latin > deva
    return right or caps


# --- 3. Sections and turns ----------------------------------------------------------------------------------------

def build_sections(pages: Iterable[dict]) -> tuple[list[dict], dict]:
    """The sections of the day and the counts of the read.

    pages: the result of read_pages or read_files, in order. A section is
    {"title", "start_page", "turns": [{"label", "text"}]}. "start_page" is the page number that the page header prints.
    A turn with no label has the label None. When the pages carry "file" and "page", each section also gets
    "pdf_file" and "pdf_page": the file and the page of the PDF where the section starts.

    Each file of the day starts with the search for the first page header, so the cover of a Full Day PDF is skipped.
    A turn goes on into the next file: a speech that crosses the end of an hourly PDF stays one turn.
    """
    sections = [{"title": START_TITLE, "start_page": None, "turns": []}]
    turn = None
    stats = {"pages": 0, "dev_mapped": 0, "dev_unmapped": 0, "front_matter_pages": 0}
    gaps = []
    started = False
    current_file = None
    for page in pages:
        stats["pages"] += 1
        lines = page["lines"]
        if page.get("file") != current_file:
            current_file = page.get("file")
            started = False
        if not started:
            if not any(PAGE_HEADER.match(line["text"]) for line in lines):
                stats["front_matter_pages"] += 1
                continue
            started = True
        stats["dev_mapped"] += page["dev_mapped"]
        stats["dev_unmapped"] += page["dev_unmapped"]
        page_no = None
        prev = None
        for line in join_wrapped_labels(lines):
            if PAGE_HEADER.match(line["text"]):
                m = re.search(r"(\d+)\s*$", line["text"])
                page_no = int(m.group(1)) if m else page_no
                continue
            line["text"] = strip_marks(line["text"])
            if (not line["text"] or re.fullmatch(r"[-—–_.…\s]+", line["text"])
                    or SUPPLEMENT_NOTE.match(line["text"])):
                continue
            gap = (line["y"] - prev["y"]) if prev else None
            if gap:
                gaps.append(gap)
            new_para = prev is None or gap is None or gap > line["size"] * 1.6
            prev = line

            label = find_label(line)
            last = sections[-1]
            where = {"pdf_file": page["file"], "pdf_page": page["page"]} if "file" in page else {}
            if label and HEADING_KEY.match(label[0]):
                title, inner = split_heading_line(label[0], label[1])
                sections.append({"title": title, "start_page": page_no, "turns": [], **where})
                turn = None
                label = inner
                if not label:
                    continue
            elif is_heading(line) or (line["all_bold"] and not label and not last["turns"]
                                      and last["title"] != START_TITLE):
                if not last["turns"] and last["title"] != START_TITLE:
                    last["title"] += " " + line["text"]     # a heading over two lines
                else:
                    sections.append({"title": line["text"], "start_page": page_no, "turns": [], **where})
                turn = None
                continue
            if label:
                turn = {"label": label[0], "paras": [label[1]] if label[1] else []}
                sections[-1]["turns"].append(turn)
            else:
                if turn is None:
                    turn = {"label": None, "paras": []}
                    sections[-1]["turns"].append(turn)
                if INTERRUPTION.match(line["text"]) or new_para or not turn["paras"]:
                    turn["paras"].append(line["text"])
                else:
                    turn["paras"][-1] += " " + line["text"]
    for section in sections:
        for t in section["turns"]:
            t["text"] = "\n\n".join(p for p in t.pop("paras") if p)
    sections = join_inner_headings(sections)
    sections = [s for s in sections if s["turns"] or s["title"] != START_TITLE]
    stats["median_line_gap"] = statistics.median(gaps) if gaps else None
    return sections, stats


def join_inner_headings(sections: list[dict]) -> list[dict]:
    """A real debate heading is followed by a speaker label or a time mark. A heading inside a speech (a numbered
    point of a laid speech, "TEXT OF CUT MOTIONS", a quote in bold) is followed by plain text. So a section that
    starts with a turn with no label goes back into the last turn before it, with its heading as a paragraph."""
    out: list[dict] = []
    for s in sections:
        prev = out[-1] if out else None
        if (prev and prev["turns"] and s["turns"] and s["turns"][0]["label"] is None
                and not BUSINESS_HEADING.search(s["title"])
                and not re.search(r"पीठासीन|in the Chair|समवेत|re-assembled|met at", s["turns"][0]["text"][:120])):
            last = prev["turns"][-1]
            last["text"] = "\n\n".join(x for x in (last["text"], s["title"], s["turns"][0]["text"]) if x)
            prev["turns"].extend(s["turns"][1:])
            continue
        out.append(s)
    return out

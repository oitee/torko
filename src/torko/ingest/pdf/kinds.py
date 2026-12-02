"""The kind of a PDF section from its heading, and the debate type string that the site and the bill steps read.

A PDF section has no sansad.in debate type. The site finds the kind of a speech from the type string
(speech_kind in src/torko/web/pages/common.py). The bill step selects the debates whose type is in BILL_TYPES
(src/torko/enrich/bills/bill_extract.py). So each section gets a type string that both read with no change.

The rules read the title of the section and the titles before it, in upper case. The first rule that matches wins:
    1. A title with 377 starts the Rule 377 matters. A later title that starts with "Re:" is a Rule 377 matter.
       A title that does not start with "Re:" ends them, unless it names 377 too.
    2. "(प्रश्न N)", "(Q. N)", "ORAL ANSWERS", "मौखिक उत्तर": Question Hour.
    3. "लोक महत्व के", "PUBLIC IMPORTANCE", "ZERO HOUR", "शून्य काल": Zero Hour.
    4. "BUDGET", "बजट", "DEMANDS FOR GRANTS", "अनुदान ... मांग": Budget.
    5. "BILL", "विधेयक", "STATUTORY RESOLUTION", "सांविधिक संकल्प", and none of "ASSENT", "अनुमति",
       "MESSAGE", "संदेश": Bill.
    6. "STATEMENT", "वक्तव्य": Statement.
    7. "DISCUSSION", "चर्चा", "CALLING ATTENTION", "ध्यान आकर्षण", "RULE 193", "नियम 193", "MOTION OF THANKS",
       "धन्यवाद प्रस्ताव": Discussion.
    8. Anything else: Other.

Private members' business lasts to the end of the day. Two signs start it:
    - a title with "PRIVATE MEMBERS", "गैर-सरकारी सदस्यों" or "गैर सरकारी"
    - a turn of the chair that announces it ("अब गैर-सरकारी सदस्यों का कार्य लिया जाएगा", "Private Members'
      Business"). It starts at the next section. On 5 December 2025 no title had the sign, and only this turn had it.
A Bill section in private members' business gets "PRIVATE MEMBERS' BILLS", which the bill step does not select.

A clause section has only a part of a bill as its title, for example "खंड 9", "Clause 13" or "पहली अनुसूची". The House
votes on each part after the debate of the bill. clause_parents gives the bill section that each one belongs to.
"""
from __future__ import annotations

import re

QUESTION_HOUR = "question_hour"

PRIVATE = re.compile(r"PRIVATE MEMBERS|गैर-सरकारी सदस्यों|गैर सरकारी")
PRIVATE_BUSINESS = re.compile(r"गैर[- ]सरकारी सदस्यों (?:का|के) कार्य|PRIVATE MEMBERS[’']? ?BUSINESS", re.I)
CHAIR = re.compile(r"SPEAKER|CHAIR|अध्यक्ष|सभापति|पीठासीन", re.I)
STATUTORY = re.compile(r"STATUTORY RESOLUTION|सांविधिक संकल्प")
BILL_WORD = re.compile(r"\bBILLS?\b|विधेयक")


def is_re(title: str) -> bool:
    return bool(re.match(r"^RE\s*:", title.upper()))


def kind_of_titles(titles: list[str]) -> list[str]:
    """The kind of each section, from its title and the titles before it."""
    out, in_377 = [], False
    for t in titles:
        u = t.upper()
        if re.search(r"377", t):
            in_377 = True
        if is_re(t) and in_377:
            out.append("rule_377")
            continue
        if not is_re(t):
            in_377 = in_377 and bool(re.search(r"377", t))
        if re.match(r"^\((?:प्रश्न|Q\.)\s*\d+\)$", t.strip()) or re.search(r"ORAL ANSWERS|मौखिक उत्तर", u):
            out.append(QUESTION_HOUR)
        elif re.search(r"लोक महत्व के|PUBLIC IMPORTANCE|ZERO HOUR|शून्य काल", u):
            out.append("zero_hour")
        elif re.search(r"BUDGET|बजट|DEMANDS? FOR GRANTS|अनुदान\S* (?:की )?(?:\S+ )?मांग", u):
            out.append("budget")
        elif (re.search(r"\bBILLS?\b|विधेयक|STATUTORY RESOLUTION|सांविधिक संकल्प", u)
              and not re.search(r"ASSENT|अनुमति|MESSAGE|संदेश", u)):
            out.append("bill")
        elif re.search(r"STATEMENT|वक्तव्य", u):
            out.append("statement")
        elif re.search(r"DISCUSSION|चर्चा|CALLING ATTENTION|ध्यान आकर्षण|RULE[- ]?193|नियम 193|"
                       r"MOTION OF THANKS|धन्यवाद प्रस्ताव", u):
            out.append("discussion")
        else:
            out.append("other")
    return out


CLAUSE_TITLE = re.compile(
    r"(?:नया\s+|NEW\s+)?(?:खंड|खण्ड|CLAUSES?)[\s\-–—]*\d+\s*[A-Zक-ह]?"
    r"|(?:\S+\s+)?अनुसूची|(?:THE\s+)?(?:\w+\s+)?SCHEDULE|अधिनियमन सूत्र|ENACTING FORMULA", re.I)


def is_clause(title: str) -> bool:
    """True when the whole title is a part of a bill. A subject that only names a clause or a schedule is not one."""
    return bool(CLAUSE_TITLE.fullmatch(title.strip()))


def clause_parents(titles: list[str]) -> dict[int, int]:
    """{place of a clause section: place of its bill section}. A clause section belongs to the last bill section
    before it. Sections of the kind Other can be between them, for example the notice about the voting machine. A
    section of another kind ends the bill. A clause section with no bill before it is not in the result."""
    out, bill = {}, None
    for i, (title, kind) in enumerate(zip(titles, kind_of_titles(titles))):
        if kind == "bill":
            bill = i
        elif kind != "other":
            bill = None
        elif bill is not None and is_clause(title):
            out[i] = bill
    return out


def bill_type(title: str, private: bool) -> str:
    u = title.upper()
    if private or PRIVATE.search(u):
        return "PRIVATE MEMBERS' BILLS"
    if STATUTORY.search(u):
        # A statutory resolution with no bill in its title is not a bill debate.
        return "STATUTORY RESOLUTION AND GOVERNMENT BILL" if BILL_WORD.search(u) else "STATUTORY RESOLUTIONS"
    return "GOVERNMENT BILLS"


def discussion_type(title: str) -> str:
    u = title.upper()
    if re.search(r"RULE[- ]?193|नियम 193", u):
        return "SHORT DURATION DISCUSSIONS (RULE-193)"
    if re.search(r"CALLING ATTENTION|ध्यान आकर्षण", u):
        return "CALLING ATTENTION (RULE-197)"   # not tested on a real sitting yet
    if re.search(r"MOTION OF THANKS|धन्यवाद प्रस्ताव", u):
        return "MOTION OF THANKS ON THE PRESIDENT'S ADDRESS"
    return "SPECIAL DISCUSSION"


SIMPLE_TYPES = {
    "rule_377": "MATTERS UNDER RULE-377",
    "zero_hour": "SPECIAL MENTION (ZERO HOUR)",
    "budget": "BUDGET (GENERAL)",   # the supplementary demands get this type too
    "statement": "STATEMENT BY MINISTER",
}


def announces_private_business(section: dict) -> bool:
    """True when a turn of the chair in the section announces the private members' business."""
    return any(t.get("label") and CHAIR.search(t["label"]) and PRIVATE_BUSINESS.search(t["text"])
               for t in section.get("turns", []))


def section_types(sections: list[dict]) -> list[tuple[str, str | None]]:
    """(kind, type string) of each section {"title", "turns"}. The type is None for Question Hour and for Other."""
    titles = [s["title"] for s in sections]
    out, private = [], False
    for section, kind in zip(sections, kind_of_titles(titles)):
        title = section["title"]
        private = private or bool(PRIVATE.search(title.upper()))
        if kind == "bill":
            out.append((kind, bill_type(title, private)))
        elif kind == "discussion":
            out.append((kind, discussion_type(title)))
        else:
            out.append((kind, SIMPLE_TYPES.get(kind)))
        private = private or announces_private_business(section)
    return out

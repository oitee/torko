"""The kind and the debate type of a PDF section (src/torko/ingest/pdf/kinds.py)."""
import json
from pathlib import Path

import pytest

from torko.enrich.bills.bill_extract import BILL_TYPES
from torko.ingest.pdf import kinds
from torko.web.pages.common import speech_kind

DATA = Path(__file__).parent / "data" / "pdf"


def sections(*titles):
    return [{"title": t, "turns": []} for t in titles]


@pytest.mark.parametrize("title, kind", [
    ("(प्रश्न 81)", "question_hour"),
    ("(Q. 84)", "question_hour"),
    ("ORAL ANSWERS TO QUESTIONS", "question_hour"),
    ("लोक महत्व के मुद्दे", "zero_hour"),
    ("*MATTERS OF PUBLIC IMPORTANCE", "zero_hour"),
    ("DEMANDS FOR GRANTS (GENERAL), 2026-27", "budget"),
    ("अनुदानों की अनुपूरक मांगें - जारी", "budget"),
    ("TRIBUNALS REFORMS BILL", "bill"),
    ("गौ संरक्षण विधेयक", "bill"),
    ("STATUTORY RESOLUTION RE: DISAPPROVAL OF AN ORDINANCE", "bill"),
    ("ASSENT TO BILLS", "other"),
    ("MESSAGE FROM RAJYA SABHA", "other"),
    ("STATEMENT BY MINISTER", "statement"),
    ("मंत्री द्वारा वक्तव्य", "statement"),
    ("DISCUSSION UNDER RULE 193", "discussion"),
    ("MOTION OF THANKS ON THE PRESIDENT'S ADDRESS", "discussion"),
    ("सभा पटल पर रखे गए पत्र", "other"),
])
def test_each_heading_rule(title, kind):
    assert kinds.kind_of_titles([title]) == [kind]


def test_re_titles_after_a_377_heading_are_rule_377_until_another_heading():
    titles = ["नियम 377 के अधीन मामले – सभा पटल पर रखे गए", "Re: Need to build a bridge", "Re: Need for a school",
              "PAPERS LAID ON THE TABLE", "Re: Something else"]
    assert kinds.kind_of_titles(titles) == ["other", "rule_377", "rule_377", "other", "other"]


def test_every_type_string_is_one_that_the_site_reads_with_the_kind_of_its_section():
    titles = ["नियम 377", "Re: x", "लोक महत्व के मुद्दे", "BUDGET (GENERAL)", "SOME BILL",
              "STATUTORY RESOLUTION AND SOME BILL", "STATEMENT RE: X", "DISCUSSION UNDER RULE 193",
              "CALLING ATTENTION TO A MATTER", "MOTION OF THANKS", "SHORT DISCUSSION ON FLOODS", "(प्रश्न 1)", "PAPERS"]
    for (kind, type_string) in kinds.section_types(sections(*titles)):
        if type_string is None:
            assert kind in ("other", "question_hour")
        else:
            assert speech_kind(type_string) == kind, type_string


@pytest.mark.parametrize("title", ["PRIVATE MEMBERS' BILLS – Introduced", "गैर-सरकारी सदस्यों के विधेयक",
                                   "गैर सरकारी सदस्यों के विधेयक - पुरःस्थापित"])
def test_a_private_members_bills_heading_never_gives_a_type_of_the_bill_step(title):
    (kind, type_string), = kinds.section_types(sections(title))
    assert type_string == "PRIVATE MEMBERS' BILLS"
    assert type_string not in BILL_TYPES


def test_the_bills_after_a_private_members_heading_are_private_to_the_end_of_the_day():
    types = [t for _, t in kinds.section_types(sections("TRIBUNALS REFORMS BILL", "PRIVATE MEMBERS' BILLS",
                                                        "RIGHT TO DISCONNECT BILL", "PAPERS", "गौ संरक्षण विधेयक"))]
    assert types[0] == "GOVERNMENT BILLS"
    assert types[2] == types[4] == "PRIVATE MEMBERS' BILLS"


def test_the_chair_announcement_of_private_members_business_starts_it_at_the_next_section():
    """5 December 2025: no title said "private members". Only the Speaker's turn in the section before did."""
    titles = json.loads((DATA / "titles_2025-12-05.json").read_text())
    secs = sections(*titles)
    first_schedule = titles.index("पहली अनुसूची")
    secs[first_schedule]["turns"] = [{"label": "माननीय अध्यक्ष",
                                      "text": "अब गैर-सरकारी सदस्यों का कार्य लिया जाएगा। आइटम नम्बर – 186."}]
    types = kinds.section_types(secs)
    government = [t for t, (k, ty) in zip(titles, types) if ty in BILL_TYPES]
    assert government == ["स्वास्थ्य सुरक्षा से राष्ट्रीय सुरक्षा उपकर विधेयक — जारी"]
    private = [ty for (k, ty) in types[first_schedule + 1:] if k == "bill"]
    assert private and set(private) == {"PRIVATE MEMBERS' BILLS"}


def test_a_minister_who_names_private_members_time_does_not_start_it():
    secs = sections("SOME BILL", "OTHER BILL")
    secs[0]["turns"] = [{"label": "THE MINISTER OF FINANCE", "text": "I know there is Private Members' Business."}]
    assert [t for _, t in kinds.section_types(secs)] == ["GOVERNMENT BILLS", "GOVERNMENT BILLS"]


def test_a_statutory_resolution_with_no_bill_is_not_a_bill_debate():
    (kind, type_string), = kinds.section_types(sections("STATUTORY RESOLUTION RE: DISAPPROVAL OF AN ORDINANCE"))
    assert type_string == "STATUTORY RESOLUTIONS"
    assert type_string not in BILL_TYPES
    (_, both), = kinds.section_types(sections("STATUTORY RESOLUTION RE: AN ORDINANCE AND SOME BILL"))
    assert both == "STATUTORY RESOLUTION AND GOVERNMENT BILL"


def test_the_private_members_resolution_of_12_december_2025_is_not_a_bill():
    """The last section of the day is a private members' resolution on air fares (20,646 words). Its title has
    "संकल्प" (resolution) and no sign of private members' business."""
    titles = json.loads((DATA / "titles_2025-12-12.json").read_text())
    (kind, type_string), = kinds.section_types(sections(titles[-1]))
    assert "संकल्प" in titles[-1]
    assert (kind, type_string) == ("other", None)


def test_the_supplementary_demands_of_15_december_2025_are_budget():
    """sansad.in typed this debate GOVERNMENT BILLS. The heading says demands for grants, so the PDF says Budget.
    It is the largest known disagreement of the kind rules (41,913 words)."""
    titles = json.loads((DATA / "titles_2025-12-15.json").read_text())
    kinds_of = dict(zip(titles, kinds.kind_of_titles(titles)))
    demands = [t for t in titles if "अनुपूरक मांग" in t]
    assert demands and all(kinds_of[t] == "budget" for t in demands)


@pytest.mark.parametrize("title, expected", [
    ("खंड 9", True), ("खंड-1", True), ("Clause 13", True), ("CLAUSE 20", True), ("अनुसूची", True), ("पहली अनुसूची", True),
    ("अधिनियमन सूत्र", True),
    ("Re: Need to include Bhojpuri language in the Eighth Schedule to the Constitution", False),
    ("(iii) Committee on Welfare of Scheduled Castes and Scheduled Tribes", False),
    ("CONSTITUTION (AMENDMENT) BILL (Amendment of the Eighth Schedule)", False),
])
def test_a_title_that_is_only_a_part_of_a_bill_is_a_clause(title, expected):
    assert kinds.is_clause(title) is expected


def test_a_clause_belongs_to_the_last_bill_before_it():
    # The order of 1 December 2026: the notice about the voting machine stands between the bill and its clauses.
    titles = ["CONSTITUTION (ONE HUNDRED AND THIRTY-SECOND AMENDMENT) BILL", "ANNOUNCEMENT RE: AUTOMATIC VOTE RECORDING SYSTEM",
              "खंड 2", "खंड 3", "DELIMITATION (SECOND) BILL", "खंड 1"]
    assert kinds.clause_parents(titles) == {2: 0, 3: 0, 5: 4}


def test_a_section_of_another_kind_ends_the_bill():
    assert kinds.clause_parents(["TRIBUNALS REFORMS BILL", "लोक महत्व के विषय", "खंड 2"]) == {}
    assert kinds.clause_parents(["खंड 2"]) == {}

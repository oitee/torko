"""Pick the bills of an uncorrected PDF debate from the official list of sansad.in.

The uncorrected PDF often prints a bill name in Hindi, so the bill step of the HTML debates finds no English name there.
This module gives the parts of the pick: the closed list of the sitting day, the input of the LLM, the checks of its
answer, the questions to the decision model, the search for the existing bills row, and the store.
src/torko/enrich/bills/pick_bills.py calls the models.

The rules:
- The LLM picks a number of the closed list. It copies the printed name and a quote from the debate, in any language.
- The decision model picks from the same list with no hint. A bill is kept only when both picks agree.
- The name and the year of a new bills row come from the list, never from a translation.
"""
from __future__ import annotations

import json
import re
from datetime import date, timedelta

from sqlalchemy import text

from torko.enrich.bills import bill_extract as be
from torko.enrich.bills.judge_bills import ROLES
from torko.llm.client import model_id
from torko.llm.decision_model import choice_probabilities, choice_q
from torko.text_match import norm

PICK_P = 0.8
ROW_P = 0.8
QUESTIONS_VERSION = "p1"
NONE = "none"

SCHEMA = {
    "type": "object",
    "properties": {
        "bills": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "number": {"type": "integer"},
                "printed": {"type": "string"},
                "quote": {"type": "string"},
                "role": {"type": "string", "enum": list(be.ROLES)},
                "summary": {"type": ["string", "null"]},
            },
            "required": ["number", "printed", "quote", "role", "summary"],
        }},
        "none_reason": {"type": ["string", "null"]},
    },
    "required": ["bills", "none_reason"],
}


# ---------------------------------------------------------------- the closed list

def open_on(bill: dict, term_start: date, day: date) -> bool:
    """True when the bill was open in the Lok Sabha on this day.

    A bill of the current term: introduced on or before the next day, and no assent before the day. The next day counts
    because a sitting can continue after midnight.
    An older bill of the Rajya Sabha also counts while it is pending, because it does not lapse when a Lok Sabha ends.
    sansad.in gives no date for a withdrawn or lapsed bill, so for an older bill the status decides. An older bill that a
    House passed before the term, or that has the status Passed with no date, is not pending.
    """
    introduced = bill["introduced_on"]
    if introduced is None or introduced > day + timedelta(days=1):
        return False
    if bill["assented_on"] and bill["assented_on"] < day:
        return False
    if introduced >= term_start:
        return True
    passes = [d for d in (bill["passed_ls_on"], bill["passed_rs_on"]) if d]
    return (bill["house"] == "Rajya Sabha" and bill["status"] not in ("Withdrawn", "Lapsed")
            and not any(d < term_start for d in passes) and not (bill["status"] == "Passed" and not passes))


def load_list(conn) -> list[dict]:
    return [dict(r) for r in conn.execute(text("""
        SELECT name, bill_year, house, ministry, introduced_on, passed_ls_on, passed_rs_on, assented_on, status
        FROM sansad_bills ORDER BY introduced_on DESC NULLS LAST, name, bill_year""")).mappings()]


def term_starts(conn) -> dict[int, date]:
    """The date of the first debate of each Lok Sabha."""
    return {t: d for t, d in conn.execute(text(
        "SELECT loksabha, min(debate_date) FROM debates WHERE debate_date IS NOT NULL GROUP BY loksabha")).all()}


def closed_list(bills: list[dict], term_start: date, day: date) -> list[dict]:
    """The bills of the list that were open on this day, the newest first. The number of a bill is its place from 1."""
    return [b for b in bills if open_on(b, term_start, day)]


def item_text(bill: dict) -> str:
    return f"{bill['name']} (introduced in the {bill['house']} on {bill['introduced_on'].isoformat()})"


def llm_input(body: str, items: list[dict]) -> str:
    """The text that the LLM reads. body is the input text of the debate. The hash of this text is stored."""
    lines = "\n".join(f"{n}. {item_text(b)}" for n, b in enumerate(items, 1))
    return f"{body}\nList of bills:\n\n{lines}\n"


# ---------------------------------------------------------------- the checks

def check_pick(raw: dict, body: str, items: list[dict]) -> tuple[dict, list[str]]:
    """Checks one bill of the answer. body is the input text of the debate with no list, so that the LLM cannot copy
    the printed name from the list. Returns the clean bill and the failed checks."""
    body_norm = norm(body)
    printed, quote = (raw.get("printed") or "").strip(), (raw.get("quote") or "").strip()
    number, role = raw.get("number"), raw.get("role")
    on_list = isinstance(number, int) and 1 <= number <= len(items)
    found = bool(norm(printed)) and norm(printed) in body_norm
    failed = []
    if not on_list:
        failed.append("number")
    if not found:
        failed.append("name")
    if not norm(quote) or norm(quote) not in body_norm:
        failed.append("quote")
    if role not in be.ROLES:
        failed.append("role")
    item = items[number - 1] if on_list else None
    return {"number": number, "item": item, "printed": printed, "quote": quote, "name_found": found,
            "role": role if role in be.ROLES else None,
            "summary": ((raw.get("summary") or "").strip() or None) if role == "moved" else None}, failed


def check_answer(answer: dict, body: str, items: list[dict]) -> tuple[list[dict], list[str]]:
    """Checks every bill of an answer. Returns the bills, each with checks_failed, and the warnings."""
    out, warnings, seen = [], [], set()
    for raw in answer.get("bills") or []:
        bill, failed = check_pick(raw, body, items)
        if not failed:
            if bill["number"] in seen:
                warnings.append(f"double bill dropped: {bill['printed']!r}")
                continue
            seen.add(bill["number"])
        warnings += [f"{bill['printed'] or '(no name)'!r}: the {f} check failed" for f in failed]
        out.append({**bill, "checks_failed": failed, "pick_p": None, "role_p": None, "row_p": None, "kept": False,
                    "bill_id": None})
    return out, warnings


# ---------------------------------------------------------------- the decision model: the second pick and the role

def pick_options(items: list[dict]) -> dict[str, str]:
    return {**{str(n): item_text(b) for n, b in enumerate(items, 1)},
            NONE: "No bill of this list is the bill with this name."}


def pick_questions(bills: list[dict], items: list[dict]) -> dict[str, dict]:
    """Two questions for each bill that passed the checks: which item of the list it is, and its role. The question
    does not show the pick of the LLM."""
    out = {}
    for pos, bill in enumerate(bills):
        if not bill["checks_failed"]:
            out[f"pick_{pos}"] = choice_q(f"Which bill of the list has the name «{bill['printed']}» in this debate? "
                                          f"The name can be in Hindi or in English. A bill with the word 'Second' or "
                                          f"another number in its name is a different bill from the bill without it.",
                                          pick_options(items))
            out[f"role_{pos}"] = choice_q(f"Is «{bill['printed']}» a bill that is before the House in this debate?",
                                          ROLES)
    return out


def apply_judgement(bills: list[dict], answers: dict, items: list[dict], keep_p: float) -> list[str]:
    """Writes the probabilities and the keep decision into each bill that passed the checks. Returns the warnings."""
    warnings = []
    for pos, bill in enumerate(bills):
        if bill["checks_failed"]:
            continue
        probs = choice_probabilities(answers[f"pick_{pos}"], list(pick_options(items)))
        roles = choice_probabilities(answers[f"role_{pos}"], list(ROLES))
        bill["pick_p"], bill["role_p"] = probs[str(bill["number"])], [roles[r] for r in ROLES]
        if bill["pick_p"] < PICK_P:
            top = max(probs, key=probs.get)
            bill["checks_failed"].append("pick")
            warnings.append(f"{bill['printed']!r}: the LLM picked {bill['item']['name']!r} "
                            f"({bill['pick_p']:.2f}), the decision model picked "
                            f"{NONE if top == NONE else items[int(top) - 1]['name']!r} ({probs[top]:.2f})")
        bill["kept"] = not bill["checks_failed"] and bill["role_p"][0] >= keep_p
    return warnings


# ---------------------------------------------------------------- the existing bills row

_SMALL = {"and", "of", "the", "for", "to", "in", "or", "on", "by", "from", "with", "at", "as", "an", "a"}


def official_name(name: str) -> str:
    """The official name in the form of bills.name: no 'The' at the start, no year at the end, and no capitals only.

    'THE DELIMITATION (SECOND) BILL, 2026.' gives 'Delimitation (Second) Bill'.
    """
    name = re.sub(r"[,\s]*\b(?:18|19|20)\d\d\s*\.?\s*$", "", " ".join(name.split()))
    name = re.sub(r"^the\s+", "", name.rstrip(". "), flags=re.IGNORECASE)
    letters = [ch for ch in name if ch.isalpha()]
    if sum(ch.isupper() for ch in letters) > 0.8 * len(letters):   # 'APPROPRIATION (No. 2) BILL' is also capitals
        name = re.sub(r"[A-Z]+(?:['’][A-Z]+)?",
                      lambda m: m.group().lower() if m.group().lower() in _SMALL else m.group().capitalize(), name)
        name = name[:1].upper() + name[1:]
    return name


def name_year(name: str) -> int | None:
    """The year at the end of an official name."""
    m = re.search(r"\b((?:18|19|20)\d\d)\s*\.?\s*$", name.strip())
    return int(m.group(1)) if m else None


def row_options(conn, item: dict, loksabha: int) -> dict[int, str]:
    """{bills.id: text} of the rows that can be this bill: the same Lok Sabha, and the year of the record or of its
    name. The text has the name, the year, and the dates of the kept debates."""
    rows = conn.execute(text("""
        SELECT b.id, b.name, b.year, array_agg(DISTINCT g.debate_date ORDER BY g.debate_date)
                                     FILTER (WHERE g.debate_date IS NOT NULL) AS dates
        FROM bills b
        LEFT JOIN bills m ON coalesce(m.merged_into, m.id) = b.id
        LEFT JOIN debate_bills d ON d.bill_id = m.id AND d.kept
        LEFT JOIN debates g ON g.id = d.debate_id
        WHERE b.merged_into IS NULL AND b.loksabha = :ls AND b.year = ANY(:years)
        GROUP BY b.id ORDER BY b.id"""),
        {"ls": loksabha, "years": sorted({y for y in (item["bill_year"], name_year(item["name"])) if y})}).all()
    return {i: f"{name}, {year}. Debated on: {', '.join(d.isoformat() for d in dates) if dates else '(no date)'}"
            for i, name, year, dates in rows}


def row_state(item: dict) -> str:
    introduced = item["introduced_on"].isoformat() if item["introduced_on"] else "(unknown)"
    return (f"Official record of a bill in the Parliament of India:\nName: {item['name']}\n"
            f"Year of the bill: {item['bill_year']}\nIntroduced in: {item['house']}, on {introduced}\n"
            f"Ministry: {item['ministry'] or '(unknown)'}\n")


ROW_QUESTION = ("Which option is the same bill as the bill in the official record? The official record can give the name "
                "of the Act after the bill passed, with a later year or a new amendment number. Use the dates of "
                "introduction and debate to decide. A bill with the word 'Second' or another number in its name is a "
                "different bill from the bill without it. If no option is this bill, choose 'none'.")


def row_question(options: dict[int, str]) -> dict[str, dict]:
    return {"row": choice_q(ROW_QUESTION, {**{str(i): t for i, t in options.items()}, NONE: "No option is this bill."})}


def chosen_row(answer: dict, options: dict[int, str]) -> tuple[int | None, float]:
    """The bills id that reaches ROW_P, or None, with the probability of the top option."""
    probs = choice_probabilities(answer, [*(str(i) for i in options), NONE])
    top = max(probs, key=probs.get)
    return (int(top) if top != NONE and probs[top] >= ROW_P else None), probs[top]


def new_row(conn, item: dict, loksabha: int) -> int:
    """The id of a new bills row with the official name. A row that has this key already is used."""
    name = official_name(item["name"])
    ordinal = be.amendment_number_text(name)
    return be.bill_id(conn, {"name": name, "year": item["bill_year"], "bill_key": be.bill_key(name, item["bill_year"]),
                             "amendment_ordinal": norm(ordinal) if ordinal else None}, loksabha)


# ---------------------------------------------------------------- the store

def store(conn, debate: dict, answer: dict, bills: list[dict], warnings: list[str], model: str, prompt_version: str,
          tokens: dict, judged_by: str, input_sha256: str) -> None:
    """Writes the answer of one uncorrected debate. An older answer of the debate is replaced. Each kept bill has its
    bill_id. An HTML debate raises ValueError: its bills come from extract_bills."""
    if debate["source"] != "uncorrected":
        raise ValueError(f"{be.debate_name(debate)} is not an uncorrected debate")
    did = debate["debate_id"]
    conn.execute(text("DELETE FROM bill_extractions WHERE debate_id = :d"), {"d": did})
    ext = conn.execute(text("""
        INSERT INTO bill_extractions (debate_id, model_id, prompt_version, input_sha256, raw, warnings, tokens)
        VALUES (:d, :m, :v, :h, CAST(:raw AS jsonb), :w, CAST(:t AS jsonb)) RETURNING id"""),
        {"d": did, "m": model_id(conn, model), "v": prompt_version, "h": input_sha256,
         "raw": json.dumps(answer, ensure_ascii=False), "w": warnings, "t": json.dumps(tokens)}).scalar()
    for pos, b in enumerate(bills, 1):
        conn.execute(text("""
            INSERT INTO debate_bills (extraction_id, debate_id, position, bill_id, printed, quote, extracted_role, summary,
                                      checks_failed, name_found, judge_role_p, judged_by, kept, list_name, list_year,
                                      pick_p, row_p)
            VALUES (:e, :d, :pos, :bid, :printed, :quote, :role, :summary, :failed, :found, :role_p, :by, :kept, :ln, :ly,
                    :pick_p, :row_p)"""),
            {"e": ext, "d": did, "pos": pos, "bid": b["bill_id"], "printed": b["printed"], "quote": b["quote"],
             "role": b["role"], "summary": b["summary"], "failed": b["checks_failed"], "found": b["name_found"],
             "role_p": b["role_p"], "by": judged_by if b["role_p"] is not None else None, "kept": b["kept"],
             "ln": b["item"]["name"] if b["item"] else None, "ly": b["item"]["bill_year"] if b["item"] else None,
             "pick_p": b["pick_p"], "row_p": b["row_p"]})

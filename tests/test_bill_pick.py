"""The bills of the uncorrected debates: the sansad.in list, the closed list, the pick, the bills row, and the retire rules.

src/torko/enrich/bills/load_bill_list.py, bill_pick.py, pick_bills.py, and src/torko/ingest/pdf/retire.py. No network and
no model. The database tests run inside one transaction and roll it back.
"""
import json
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import text

from torko.enrich.bills import bill_pick as bp, extract_bills, judge_bills, load_bill_list as lbl, merge_bills, pick_bills
from torko.ingest.pdf import config, retire

FROZEN = json.loads((Path(__file__).parent / "data" / "bills" / "pdf_2026-11-30.json").read_text(encoding="utf-8"))
DATES = ("introduced_on", "passed_ls_on", "passed_rs_on", "assented_on")
ITEMS = [{**b, **{k: date.fromisoformat(b[k]) if b[k] else None for k in DATES}} for b in FROZEN["items"]]
TERM_START, DAY = date(2024, 6, 24), date(2026, 11, 30)


def bill(**changes):
    return {"name": "THE X BILL, 2026", "bill_year": 2026, "house": "Lok Sabha", "ministry": "LAW",
            "introduced_on": date(2026, 8, 3), "passed_ls_on": None, "passed_rs_on": None, "assented_on": None,
            "status": "Pending", **changes}


# --- the closed list ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("changes, expected", [
    ({}, True),
    ({"introduced_on": date(2026, 12, 1)}, True),     # a sitting that goes on after midnight
    ({"introduced_on": date(2026, 12, 2)}, False),
    ({"introduced_on": None}, False),
    ({"assented_on": date(2026, 11, 29)}, False),
    ({"assented_on": DAY}, True),                     # the assent came on the day or later
    ({"passed_ls_on": date(2026, 8, 10)}, True),      # the Lok Sabha can still debate the amendments of the Rajya Sabha
    ({"status": "Withdrawn"}, True),                  # the withdrawal is a debate of the term
    ({"introduced_on": date(2019, 12, 11)}, False),   # a Lok Sabha bill lapses with its Lok Sabha
    ({"introduced_on": date(2019, 2, 11), "house": "Rajya Sabha"}, True),
    ({"introduced_on": date(2019, 2, 11), "house": "Rajya Sabha", "status": "Lapsed"}, False),
    ({"introduced_on": date(2010, 5, 5), "house": "Rajya Sabha", "status": "Passed",
      "passed_rs_on": date(2010, 5, 5)}, False),
    ({"introduced_on": date(2000, 12, 15), "house": "Rajya Sabha", "status": "Passed"}, False),
])
def test_a_bill_is_on_the_list_from_its_introduction_to_its_assent(changes, expected):
    assert bp.open_on(bill(**changes), TERM_START, DAY) is expected


def test_an_older_day_gets_the_list_of_that_day():
    passed = bill(introduced_on=date(2025, 2, 13), assented_on=date(2025, 8, 21), status="Assented")
    assert bp.open_on(passed, TERM_START, date(2025, 3, 1)) and not bp.open_on(passed, TERM_START, DAY)


# --- the list of sansad.in ----------------------------------------------------------------------------------------

def record(**changes):
    return {"billName": "The Y Bill, 2015", "billYear": 2015, "billIntroducedInHouse": "Lok Sabha", "ministryName": "FINANCE",
            "billIntroducedDate": "2015-05-06 00:00:00.0", "billPassedInLSDate": None, "billPassedInRSDate": None,
            "billAssentedDate": None, "status": "Withdrawn", **changes}


def test_the_two_date_forms_are_read():
    assert lbl.parse_date("26/12/2015") == date(2015, 12, 26)
    assert lbl.parse_date("2026-11-30 00:00:00.0") == DAY
    assert lbl.parse_date(None) is None and lbl.parse_date("no date") is None


def test_records_with_one_name_and_year_are_one_row():
    again = record(billName="THE  Y BILL, 2015", billIntroducedDate="2015-07-27 00:00:00.0",
                   billAssentedDate="26/12/2015", status="Assented")
    rows = lbl.merge_records([again, record(), record(billYear=2016)])
    assert len(rows) == 2
    row = next(r for r in rows if r["bill_year"] == 2015)
    assert (row["introduced_on"], row["assented_on"], row["status"]) == (date(2015, 5, 6), date(2015, 12, 26), "Assented")


def test_every_page_is_read_and_an_incomplete_list_is_an_error():
    pages = {1: [record()], 2: [record(billYear=2016)]}
    answer = lambda total: lambda n: {"_metadata": {"totalPages": 2, "totalElements": total}, "records": pages[n]}
    assert len(lbl.fetch_all(answer(2))) == 2
    with pytest.raises(lbl.BillListError):
        lbl.fetch_all(answer(3))


def test_a_failure_of_sansad_in_keeps_the_old_list_and_ends_with_success(monkeypatch, capsys):
    monkeypatch.setattr(config, "load", lambda: config.PdfConfig("pdf", date(2026, 11, 30), True))
    monkeypatch.setattr(lbl, "fetch_page", lambda page: (_ for _ in ()).throw(OSError("no answer")))
    monkeypatch.setattr(lbl, "fetch_all", lambda: lbl.fetch_page(1))
    monkeypatch.setattr(lbl, "get_engine", lambda: pytest.fail("the old list must stay"))
    lbl.main()
    assert "ERROR" in capsys.readouterr().out


def test_the_mode_html_needs_no_list(monkeypatch):
    monkeypatch.setattr(config, "load", lambda: config.PdfConfig("html", None, True))
    monkeypatch.setattr(lbl, "fetch_all", lambda: pytest.fail("the mode html must ask sansad.in nothing"))
    lbl.main()


# --- the checks and the second pick, on the real answers of 30 November 2026 --------------------------------------

def check(debate_id):
    d = FROZEN["debates"][debate_id]
    return bp.check_answer(d["raw"], d["input"], ITEMS)


@pytest.mark.parametrize("debate_id, names", [
    ("66401", ["THE DELIMITATION BILL, 2026."]),
    ("66403", ["THE CONSTITUTION (ONE HUNDRED AND THIRTY-SECOND AMENDMENT) BILL, 2026"]),
    ("66404", ["THE UNION TERRITORIES LAWS (AMENDMENT) SECOND BILL, 2026"]),
    ("66405", ["THE DELIMITATION (SECOND) BILL, 2026"]),
    ("66407", ["THE CONSTITUTION (ONE HUNDRED AND THIRTY-SECOND AMENDMENT) BILL, 2026",
               "THE UNION TERRITORIES LAWS (AMENDMENT) SECOND BILL, 2026", "THE DELIMITATION (SECOND) BILL, 2026"]),
])
def test_the_hindi_names_of_30_november_pass_the_checks(debate_id, names):
    bills, warnings = check(debate_id)
    assert [b["item"]["name"] for b in bills] == names
    assert all(b["checks_failed"] == [] for b in bills) and warnings == []


@pytest.mark.parametrize("changes, failed", [
    ({"number": 0}, "number"), ({"number": 999}, "number"),
    ({"printed": "THE DELIMITATION (SECOND) BILL, 2026"}, "name"),   # copied from the list, not from the debate
    ({"quote": "words that the debate does not have"}, "quote"),
    ({"role": "maybe"}, "role"),
])
def test_a_bill_that_fails_a_check_is_not_asked(changes, failed):
    d = FROZEN["debates"]["66405"]
    answer = {"bills": [{**d["raw"]["bills"][0], **changes}]}
    bills, _ = bp.check_answer(answer, d["input"], ITEMS)
    assert bills[0]["checks_failed"] == [failed] and bp.pick_questions(bills, ITEMS) == {}


def test_the_second_pick_does_not_show_the_first_pick():
    bills, _ = check("66405")
    questions = bp.pick_questions(bills, ITEMS)
    assert "परिसीमन (दूसरा) विधेयक" in questions["pick_0"]["instructions"]
    assert "DELIMITATION" not in questions["pick_0"]["instructions"]
    assert list(questions["pick_0"]["criteria"]) == [str(n) for n in range(1, len(ITEMS) + 1)] + ["none"]


def judged(pick, moved=0.99):
    bills, _ = check("66405")
    answers = {"pick_0": {"probabilities": pick},
               "role_0": {"probabilities": {"moved": moved, "mentioned": 1 - moved}}}
    return bills, bp.apply_judgement(bills, answers, ITEMS, judge_bills.KEEP_P)


@pytest.mark.parametrize("pick, moved, kept, failed", [
    ({"2": 0.80, "6": 0.20}, 0.99, True, []),
    ({"2": 0.79, "6": 0.21}, 0.99, False, ["pick"]),
    ({"6": 0.95}, 0.99, False, ["pick"]),            # the first Delimitation Bill
    ({"none": 0.95}, 0.99, False, ["pick"]),
    ({"2": 0.99}, 0.60, False, []),                  # only mentioned
])
def test_a_bill_is_kept_when_both_picks_agree_and_the_bill_is_moved(pick, moved, kept, failed):
    bills, _ = judged(pick, moved)
    assert bills[0]["kept"] is kept and bills[0]["checks_failed"] == failed


# --- the bills row ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name, expected", [
    ("THE DELIMITATION (SECOND) BILL, 2026.", "Delimitation (Second) Bill"),
    ("THE CONSTITUTION (ONE HUNDRED AND THIRTY-SECOND AMENDMENT) BILL, 2026",
     "Constitution (One Hundred and Thirty-Second Amendment) Bill"),
    ("THE BANKERS' BOOKS EVIDENCE BILL, 2026", "Bankers' Books Evidence Bill"),
    ("THE APPROPRIATION (No. 2) BILL, 2025", "Appropriation (No. 2) Bill"),
    ("The Income-tax Bill, 2025", "Income-tax Bill"),
])
def test_a_new_row_gets_the_official_name_in_the_form_of_the_site(name, expected):
    assert bp.official_name(name) == expected


def test_a_row_is_chosen_only_at_the_limit():
    options = {7: "A Bill, 2026", 9: "B Bill, 2026"}
    assert bp.chosen_row({"probabilities": {"7": 0.8, "none": 0.2}}, options) == (7, 0.8)
    assert bp.chosen_row({"probabilities": {"7": 0.79, "none": 0.21}}, options) == (None, 0.79)
    assert bp.chosen_row({"probabilities": {"none": 0.99}}, options) == (None, 0.99)


def test_a_bill_of_two_debates_has_one_row_call(monkeypatch):
    calls, open_now = [], []

    class Engine:
        @contextmanager
        def connect(self):
            open_now.append(1)
            yield None
            open_now.pop()

    def decide(*a):
        assert not open_now   # no connection stays open during a call
        calls.append(1)
        return {"answers": {"row": {"probabilities": {"7": 0.9, "none": 0.1}}}}
    monkeypatch.setattr(bp, "row_options", lambda *a: {7: "A Bill, 2026"})
    monkeypatch.setattr(pick_bills.dm, "decide", decide)
    found = {}
    assert [pick_bills.find_row(Engine(), ITEMS[0], 18, "key", found) for _ in range(2)] == [(7, 0.9), (7, 0.9)]
    assert len(calls) == 1


# --- the database -------------------------------------------------------------------------------------------------

@pytest.fixture
def conn():
    from torko.db.engine import get_engine
    try:
        c = get_engine().connect()
    except Exception as exc:  # no database on this machine
        pytest.skip(f"no database: {exc!s:.80}")
    trans = c.begin()
    if not c.execute(text("SELECT to_regclass('pipeline.sansad_bills')")).scalar():
        trans.rollback()
        c.close()
        pytest.skip("the database does not have pipeline.sansad_bills: run db/init/25-sansad-bills.sql")
    yield c
    trans.rollback()
    c.close()


def add_debate(conn, section=1, sitting=None, day="2099-01-02") -> tuple[int, int]:
    """A provisional bill debate with one turn. Returns the sitting and the debate."""
    sitting = sitting or conn.execute(text("""
        INSERT INTO sittings (term, session, sitting_date, version, files, fingerprint, full_day, state)
        VALUES (18, 99, :d, :s, '[]', repeat('a', 64), true, 'published') RETURNING id"""), {"d": day, "s": section}).scalar()
    debate = conn.execute(text("""
        INSERT INTO debates (loksabha, session, dbslno, sitting_id, section_no, source, type_source, raw_html, mp_list_raw,
                             title, debate_type, debate_date, source_url, raw_html_sha256)
        VALUES (18, 99, NULL, :s, :n, 'uncorrected', 'heading', '', '[]', 'परिसीमन (दूसरा) विधेयक', 'GOVERNMENT BILLS', :d,
                'pdf', repeat('0', 64)) RETURNING id"""), {"s": sitting, "n": section, "d": day}).scalar()
    conn.execute(text("INSERT INTO turns (debate_id, seq, text, word_count, char_count) "
                      "VALUES (:d, 0, 'परिसीमन (दूसरा) विधेयक', 3, 20)"), {"d": debate})
    return sitting, debate


def add_bill(conn, name="Test Bill", **columns) -> int:
    values = {"summary": None, "model": None, "sha": None, "merged": None, **columns}
    return conn.execute(text("""
        INSERT INTO bills (name, year, loksabha, bill_key, summary, summary_model_id, summary_input_sha256, merged_into)
        VALUES (:n, 2099, 18, :k, :summary, :model, :sha, :merged) RETURNING id"""),
        {"n": name, "k": f"{name}-2099-ls18", **values}).scalar()


def link(conn, debate: int, bill_id: int, summary=None, position=1) -> None:
    model = conn.execute(text("SELECT id FROM models ORDER BY id LIMIT 1")).scalar()
    ext = conn.execute(text("""
        INSERT INTO bill_extractions (debate_id, model_id, prompt_version, input_sha256, raw)
        VALUES (:d, :m, 'pdf_v1', repeat('0', 64), '{}') RETURNING id"""), {"d": debate, "m": model}).scalar()
    conn.execute(text("""
        INSERT INTO debate_bills (extraction_id, debate_id, position, bill_id, printed, quote, name_found, kept, summary)
        VALUES (:e, :d, :p, :b, 'x', 'x', true, true, :s)"""),
        {"e": ext, "d": debate, "p": position, "b": bill_id, "s": summary})


def test_the_answer_of_an_uncorrected_debate_is_stored_and_the_html_steps_leave_it_alone(conn):
    _, debate_id = add_debate(conn)
    debate = {"debate_id": debate_id, "source": "uncorrected", "loksabha": 18}
    bills, warnings = check("66405")
    bills[0].update(pick_p=0.99, role_p=[0.99, 0.01, 0.0], row_p=0.95, kept=True, bill_id=bp.new_row(conn, ITEMS[1], 18))
    for _ in range(2):   # a second answer replaces the first one
        bp.store(conn, debate, {"bills": []}, bills, warnings, "test-model-x", "pdf_v1", {}, "jev p1", "0" * 64)
    row = conn.execute(text("SELECT * FROM debate_bills WHERE debate_id = :d"), {"d": debate_id}).mappings().one()
    assert (row["kept"], row["list_name"], row["list_year"]) == (True, "THE DELIMITATION (SECOND) BILL, 2026", 2026)
    assert debate_id in pick_bills.picked(conn)
    assert extract_bills.all_debates(conn, None, [debate_id]) == []
    assert judge_bills.scope_rows(conn, [debate_id], force=True) == {}
    assert debate_id not in judge_bills.all_judged_keys(conn)
    assert pick_bills.select(conn, []) == [] and pick_bills.select(conn, [debate_id]) == [debate_id]


def test_an_html_debate_is_not_stored(conn):
    with pytest.raises(ValueError, match="not an uncorrected debate"):
        bp.store(conn, {"debate_id": 1, "source": "html", "loksabha": 18, "session": 1, "dbslno": 1}, {}, [], [], "m",
                 "pdf_v1", {}, "j", "0" * 64)


def test_the_row_options_have_the_same_year_and_no_merged_row(conn):
    kept = add_bill(conn, "Alpha Bill")
    merged = add_bill(conn, "Alfa Bill", merged=kept)
    _, debate = add_debate(conn)
    link(conn, debate, merged)
    options = bp.row_options(conn, bill(bill_year=2099), 18)
    assert options[kept] == "Alpha Bill, 2099. Debated on: 2099-01-02"
    assert merged not in options and bp.row_options(conn, bill(bill_year=2098, name="X Bill, 2098"), 18) == {}


def test_retire_deletes_a_bill_with_no_debate_left_and_marks_a_bill_that_lost_a_debate(conn):
    model = conn.execute(text("SELECT id FROM models ORDER BY id LIMIT 1")).scalar()
    sitting, first = add_debate(conn)
    _, second = add_debate(conn, section=2, day="2099-01-03")
    _, third = add_debate(conn, section=3, day="2099-01-04")
    other = add_bill(conn, "Other Bill", summary="joined", model=model, sha="a" * 64)
    alone = add_bill(conn, "Alone Bill")
    shared = add_bill(conn, "Shared Bill", summary="joined", model=model, sha="a" * 64)
    link(conn, third, other)
    link(conn, first, alone)
    conn.execute(text("UPDATE bills SET next_id = :a WHERE id = :b"), {"a": alone, "b": other})
    conn.execute(text("INSERT INTO bill_arguments (bill_id, side, position, label, prompt_version, input_sha256) "
                      "VALUES (:b, 'for', 1, 'x', 'v0', repeat('0', 64))"), {"b": alone})
    link(conn, second, shared, "Summary.")
    conn.execute(text("UPDATE debates SET sitting_id = :s WHERE id = :d"), {"s": sitting, "d": first})
    ext = conn.execute(text("SELECT extraction_id FROM debate_bills WHERE debate_id = :d"), {"d": first}).scalar()
    conn.execute(text("""INSERT INTO debate_bills (extraction_id, debate_id, position, bill_id, printed, quote, name_found, kept)
                         VALUES (:e, :d, 2, :b, 'x', 'x', true, true)"""), {"e": ext, "d": first, "b": shared})
    assert retire.retire(conn, [sitting], "replaced")["bills"] == 1
    left = {r.id: r.summary_input_sha256 for r in conn.execute(text(
        "SELECT id, summary_input_sha256 FROM bills WHERE id = ANY(:b)"), {"b": [other, alone, shared]})}
    assert left == {other: "a" * 64, shared: None}


def test_a_marked_bill_with_no_summary_left_loses_its_joined_summary(conn):
    model = conn.execute(text("SELECT id FROM models ORDER BY id LIMIT 1")).scalar()
    marked = add_bill(conn, "Marked Bill", summary="old", model=model)
    joined = add_bill(conn, "Joined Bill", summary="joined", model=model, sha="a" * 64)
    merge_bills.copy_single_summaries(conn)
    rows = dict(conn.execute(text("SELECT id, summary FROM bills WHERE id = ANY(:b)"), {"b": [marked, joined]}).all())
    assert rows == {marked: None, joined: "joined"}


def test_a_deleted_row_does_not_undo_the_other_merges_of_its_group(conn, monkeypatch):
    a, b = add_bill(conn, "Merge A"), add_bill(conn, "Merge B")
    pair = lambda x, y: {"key_a": f"{x}-2099-ls18", "key_b": f"{y}-2099-ls18", "decision": "merge"}
    monkeypatch.setattr(merge_bills, "read_merges", lambda conn: [pair("Merge A", "Merge B"), pair("Merge B", "Deleted")])
    merge_bills.apply_merges(conn)
    assert conn.execute(text("SELECT merged_into FROM bills WHERE id = :b"), {"b": b}).scalar() == a

import pytest

from torko.enrich.bills.merge_bills import blocked, groups, join_input, next_links, number_marks, pick_kept


def b(name, year=2009, ordinal=None, loksabha=15):
    return {"name": name, "year": year, "amendment_ordinal": ordinal, "loksabha": loksabha}


@pytest.mark.parametrize("x, y, reason", [
    (b("Appropriation (No. 2) Bill"), b("Appropriation (No. 3) Bill"), "digits"),
    (b("Central Goods and Services Tax (Second Amendment) Bill"), b("Central Goods and Services Tax (Amendment) Bill"),
     "ordinal words"),
    (b("Constitution (One Hundred and Twenty-Eighth Amendment) Bill", 2023, "one hundred and twenty-eighth"),
     b("Constitution (One Hundred and Thirty-First Amendment) Bill", 2023, "one hundred and thirty-first"),
     "amendment number"),
    (b("Constitution (One Hundred and Twenty-Eighth Amendment) Bill", 2023, "one hundred and twenty-eighth"),
     b("Constitution (One Hundred and Thirty-First Amendment) Bill", 2026, "one hundred and thirty-first"), "year"),
    (b("Finance (No. 2) Bill"), b("Finance Bill (No. 2)"), None),
    # A real case: the merge step joined the 14th and the 15th Lok Sabha bills of this name.
    (b("Indian Trusts (Amendment)", loksabha=14), b("Indian Trusts (Amendment) Bill", loksabha=15), "term"),
    (b("Indian Trusts (Amendment)", loksabha=15), b("Indian Trusts (Amendment) Bill", loksabha=15), None),
    (b("Streeet Vendors (Protection of Livelihood) Bill"), b("Street Vendors (Protection of Livelihood) Bill"), None),
])
def test_hard_rules(x, y, reason):
    assert blocked(x, y) == reason


def test_number_marks_reads_digits_and_ordinal_words():
    assert number_marks("Constitution (Ninety-Sixth Amendment) Bill") == ((), ("ninety", "sixth"))
    assert number_marks("Appropriation (Railways) No. 6 Bill") == (("6",), ())


def test_a_chain_of_pairs_is_one_group():
    assert sorted(map(sorted, groups([("a", "b"), ("b", "c"), ("x", "y")]))) == [["a", "b", "c"], ["x", "y"]]


def test_the_kept_bill_has_the_most_debates_then_the_lowest_id():
    assert pick_kept({"a", "b", "c"}, {"a": 1, "b": 3, "c": 3}, {"a": 1, "b": 9, "c": 5}) == "c"


def test_join_input_numbers_each_summary():
    text = join_input("Wakf (Amendment) Bill", 2010, ["One.", "Two."])
    assert "Wakf (Amendment) Bill, 2010" in text and "1. One." in text and "2. Two." in text


def row(i, key, kept=None, year=2019):
    """A bills row from its stored key, for example "x-2019-ls16": name x, year 2019, Lok Sabha 16."""
    name, _, term = key.rsplit("-", 2)
    return {"id": i, "kept_id": kept or i, "bill_key": key, "name": name, "year": year, "loksabha": int(term[2:])}


def test_the_same_name_in_the_next_term_links_the_two_bills():
    # A real case: the Citizenship (Amendment) Bill of January 2019 and the new bill of December 2019.
    rows = [row(4145, "citizenshipamendmentbill-2019-ls17"), row(9001, "citizenshipamendmentbill-2019-ls16")]
    assert next_links(rows, []) == {9001: 4145}


def test_a_merge_answer_links_two_spellings_in_adjacent_terms():
    rows = [row(3279, "indiantrustsamendment-2009-ls14", year=2009),
            row(3305, "indiantrustsamendmentbill-2009-ls15", year=2009)]
    pairs = [("indiantrustsamendment-2009-ls14", "indiantrustsamendmentbill-2009-ls15")]
    assert next_links(rows, []) == {}
    assert next_links(rows, pairs) == {3279: 3305}


def test_a_merged_spelling_counts_for_its_kept_bill():
    rows = [row(1, "abill-2009-ls14", year=2009), row(2, "a-2009-ls14", kept=1, year=2009),
            row(3, "a-2009-ls15", year=2009)]
    assert next_links(rows, []) == {1: 3}


def test_no_link_across_a_gap_a_year_or_two_candidates():
    assert next_links([row(1, "x-2019-ls15"), row(2, "x-2019-ls17")], []) == {}
    assert next_links([row(1, "x-2019-ls16"), row(2, "x-2020-ls17", year=2020)], []) == {}
    rows = [row(1, "x-2019-ls16"), row(2, "x-2019-ls17"), row(3, "xbill-2019-ls17")]
    assert next_links(rows, [("x-2019-ls16", "xbill-2019-ls17")]) == {}


def test_a_bill_is_joined_when_its_join_is_missing_or_its_summaries_changed():
    from types import SimpleNamespace as Row
    from torko.enrich.bills.merge_bills import bills_to_join, input_hash
    found = {1: ["a", "b"], 2: ["a", "b"], 3: ["a", "b", "c"], 4: ["a"]}
    joined = input_hash(join_input("Bill", 2019, ["a", "b"]))
    bills = [Row(id=1, name="Bill", year=2019, summary_model_id=5, summary_input_sha256=joined),
             Row(id=2, name="Bill", year=2019, summary_model_id=None, summary_input_sha256=None),
             Row(id=3, name="Bill", year=2019, summary_model_id=5, summary_input_sha256=joined),
             Row(id=4, name="Bill", year=2019, summary_model_id=None, summary_input_sha256=None)]
    assert [b.id for b in bills_to_join(found, bills)] == [2, 3]


def test_apply_stops_when_the_table_has_no_answers():
    from torko.enrich.bills.merge_bills import check_merges_exist
    with pytest.raises(SystemExit, match="no rows"):
        check_merges_exist([])
    check_merges_exist([{"decision": "apart"}])


def test_a_pair_with_an_answer_in_the_other_order_is_not_asked_again():
    from torko.enrich.bills.merge_bills import answered_pairs
    rows = [{"key_a": "b-2009", "key_b": "a-2009", "judged_by": "dm m1"},
            {"key_a": "c-2009", "key_b": "d-2009", "judged_by": "dm m0"}]
    done = answered_pairs(rows, "dm m1")
    assert frozenset(("a-2009", "b-2009")) in done
    assert frozenset(("c-2009", "d-2009")) not in done

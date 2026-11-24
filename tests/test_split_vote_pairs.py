from torko.enrich.tags.split_vote_pairs import collect, split_pair


def test_two_tags_that_share_the_vote_make_a_pair():
    assert split_pair({"MNREGA": 0.5, "NREGA": 0.4, "NONE": 0.05}) == (("MNREGA", 0.5), ("NREGA", 0.4))


def test_none_is_never_one_of_the_pair():
    assert split_pair({"NONE": 0.5, "Budget": 0.3, "Fund Allocation": 0.1}) is None


def test_a_weak_second_tag_makes_no_pair():
    assert split_pair({"Budget": 0.6, "Fund Allocation": 0.15}) is None


def test_a_low_total_makes_no_pair():
    assert split_pair({"Budget": 0.35, "Fund Allocation": 0.3}) is None


def test_the_pair_key_is_the_same_in_both_orders():
    rows = [("Rail budget", "topic", 4, {"Rail Budget": 0.5, "Railway Budget": 0.4}),
            ("Railway budget", "topic", 2, {"Railway Budget": 0.6, "Rail Budget": 0.3})]
    pairs = collect(rows)
    assert list(pairs) == [("Rail Budget", "Railway Budget")]
    assert pairs[("Rail Budget", "Railway Budget")]["p_a"] == [0.5, 0.3]


from torko.enrich.tags.split_vote_pairs import answer_row, check_answers, open_merges, review_rows  # noqa: E402


def ans(pair, mark, keep="", confidence="high", note=""):
    return {"pair": pair, "mark": mark, "keep": keep, "confidence": confidence, "note": note}


def test_a_good_answer_has_no_problem():
    rows, problems = check_answers([ans("T1_2", "merge", "b"), ans("T3_4", "related")], ["T1_2", "T3_4"])
    assert problems == []
    assert rows[1]["keep"] is None and rows[0]["keep"] == "b"


def test_an_answer_in_another_order_or_with_a_missing_pair_is_asked_again():
    _, problems = check_answers([ans("T3_4", "related"), ans("T1_2", "related")], ["T1_2", "T3_4"])
    assert problems
    _, problems = check_answers([ans("T1_2", "related")], ["T1_2", "T3_4"])
    assert problems


def test_only_a_merge_names_a_kept_tag():
    _, problems = check_answers([ans("T1_2", "merge")], ["T1_2"])
    assert any("keep value" in p for p in problems)
    _, problems = check_answers([ans("T1_2", "related", "a")], ["T1_2"])
    assert any("keep value" in p for p in problems)


def test_an_unknown_mark_or_a_note_with_a_tab_is_a_problem():
    _, problems = check_answers([ans("T1_2", "same")], ["T1_2"])
    assert any("unknown mark" in p for p in problems)
    _, problems = check_answers([ans("T1_2", "related", note="a\tb")], ["T1_2"])
    assert any("note" in p for p in problems)


def test_the_kept_tag_of_an_answer_row_is_the_tag_name():
    p = {"tag_a": "Rail Budget", "tag_b": "Railway Budget"}
    assert answer_row(p, {"mark": "merge", "keep": "b", "confidence": "high", "note": None})["keep"] == "Railway Budget"
    assert answer_row(p, {"mark": "related", "keep": None, "confidence": "low", "note": None})["keep"] is None


def line(decision, a="Rail Budget", b="Railway Budget", into="", new_name="", reason=""):
    return {"tag_a": a, "tag_b": b, "decision": decision, "tag_into": into, "new_name": new_name, "new_type": "",
            "reason": reason}


def test_review_rows_turn_each_filled_line_into_a_decision():
    rows, problems = review_rows([line("merge", into="Railway Budget", reason="one budget"), line(""),
                                  line("no", a="Coconut", b="Coconut Palms"),
                                  line("target", a="", b="", into="Tribals", new_name="Adivasis")])
    assert problems == []
    assert [(r["decision"], r["tag_from"], r["tag_into"]) for r in rows] == [
        ("merge", "Rail Budget", "Railway Budget"), ("no", "Coconut", "Coconut Palms"), ("target", None, "Tribals")]
    assert rows[0]["reason"] == "one budget" and rows[2]["new_name"] == "Adivasis"


def test_a_merge_into_a_tag_outside_the_pair_is_a_problem():
    rows, problems = review_rows([line("merge", into="Budget")])
    assert rows == [] and problems == ["line 2: tag_into 'Budget' is not one of the pair"]


def test_only_a_merge_mark_with_no_decision_is_open():
    have = {("A", "B"): {"mark": "merge"}, ("C", "D"): {"mark": "merge"}, ("E", "F"): {"mark": "related"}}
    decisions = [{"decision": "no", "tag_from": "A", "tag_into": "B"}, {"decision": "target", "tag_from": None,
                                                                        "tag_into": "D"}]
    assert open_merges(have, decisions) == [("C", "D")]


def test_a_pair_that_the_prompt_names_as_an_example_is_never_in_a_check(tmp_path):
    from torko.enrich.tags.split_vote_pairs import prompt_pairs
    p = tmp_path / "prompt.md"
    p.write_text("Examples: `Tea` and `Tea Industry`.\nAlso `Madras`.\n`Chennai` alone.\n", encoding="utf-8")
    assert prompt_pairs(p) == {frozenset(("Tea", "Tea Industry"))}

from collections import Counter

from torko.enrich.subjects.subject_parents import (NONE, build_candidates, needs_decision, parent_question, parent_state,
                                     pick_examples)


def test_linked_tags_come_first_by_speeches_then_near_tags_that_are_new():
    cands = build_candidates(Counter({7: 3, 5: 10}), [(5, 0.2), (9, 0.25), (7, 0.3), (11, 0.31), (12, 0.4)],
                             max_linked=10, n_near=2)
    assert [(c["tag_id"], c["source"]) for c in cands] == [(5, "linked"), (7, "linked"), (9, "near"), (11, "near")]
    assert cands[0]["distance"] == 0.2


def test_a_subject_with_no_linked_name_gets_only_near_tags():
    cands = build_candidates(Counter(), [(1, 0.1), (2, 0.2), (3, 0.3), (4, 0.4)], n_near=3)
    assert [c["tag_id"] for c in cands] == [1, 2, 3]


def test_the_number_of_linked_tags_has_a_limit():
    cands = build_candidates(Counter({i: 100 - i for i in range(20)}), [], max_linked=10, n_near=3)
    assert len(cands) == 10 and cands[0]["tag_id"] == 0


def test_needs_decision():
    v = "jev p1"
    assert needs_decision(None, v, 10)
    assert needs_decision({"decided_by": "jev p0", "parent_tag_id": 3, "tag_set_version": 10}, v, 10)
    assert not needs_decision({"decided_by": v, "parent_tag_id": 3, "tag_set_version": 5}, v, 10)
    assert needs_decision({"decided_by": v, "parent_tag_id": None, "tag_set_version": 5}, v, 10)
    assert not needs_decision({"decided_by": v, "parent_tag_id": None, "tag_set_version": 10}, v, 10)
    assert needs_decision({"decided_by": v, "parent_tag_id": 3, "tag_set_version": 10}, v, 10, force=True)


def test_the_question_offers_none_and_says_a_narrower_tag_does_not_cover():
    q = parent_question("Religious tourism development", {"PRASAD Scheme": "A scheme. Type: scheme."})
    assert set(q["criteria"]) == {"PRASAD Scheme", NONE}
    assert "only one part of the subject does not cover it" in q["instructions"]


def test_the_state_lists_names_and_examples():
    names = [{"id": i, "name": f"n{i}", "n_speeches": 12 - i} for i in range(12)]
    s = parent_state("Wage arrears", names, 40, [{"mention": "wages are due", "summary": "The member asks."}])
    assert "Subject: Wage arrears" in s and "- n0 (12 speeches)" in s and "and 2 other names" in s
    assert "wages are due" in s


def test_examples_come_from_several_names_without_a_repeated_speech():
    names = [{"id": 1}, {"id": 2}]
    by_name = {1: [{"speech_id": 10}, {"speech_id": 11}], 2: [{"speech_id": 10}, {"speech_id": 12}]}
    assert [e["speech_id"] for e in pick_examples(names, by_name, 3)] == [10, 11, 12]


def test_the_strict_rule_needs_one_linked_tag_that_is_also_nearest():
    from torko.enrich.subjects.subject_parents import strict_rule
    near = lambda t, d: {"tag_id": t, "source": "near", "distance": d}
    linked = lambda t, d: {"tag_id": t, "source": "linked", "distance": d}
    assert strict_rule([linked(1, 0.2), near(2, 0.3)]) == 0
    assert strict_rule([linked(1, 0.2), near(2, 0.1)]) is None
    assert strict_rule([linked(1, 0.2), linked(3, 0.25), near(2, 0.3)]) is None
    assert strict_rule([linked(1, None), near(2, 0.3)]) is None
    assert strict_rule([near(2, 0.3)]) is None


def test_rule_and_pilot_answers_stay_unless_forced():
    v = "jev p1"
    assert not needs_decision({"decided_by": "batch gemini-flash p1", "parent_tag_id": None, "tag_set_version": 1}, v, 10)
    assert not needs_decision({"decided_by": "rule linked+nearest p1", "parent_tag_id": 3, "tag_set_version": 1}, v, 10)
    assert needs_decision({"decided_by": "batch gemini-flash p1", "parent_tag_id": None, "tag_set_version": 1}, v, 10, force=True)


def _linked(t, d):
    return {"tag_id": t, "source": "linked", "speeches": 4, "distance": d}


def _near(t, d):
    return {"tag_id": t, "source": "near", "speeches": 0, "distance": d}


def test_the_strict_rule_decides_first_and_the_rest_go_to_the_model():
    from torko.enrich.subjects.subject_parents import split_by_rule
    a, b = {"id": 1, "key": "1 2"}, {"id": 2, "key": "3"}
    by_rule, by_model = split_by_rule([(a, [_linked(7, 0.2), _near(8, 0.3)]), (b, [_linked(7, 0.4), _near(8, 0.3)])])
    assert [(s["id"], i) for s, _, i in by_rule] == [(1, 0)]
    assert [s["id"] for s, _ in by_model] == [2]


def test_a_rule_row_names_the_rule_and_the_parent():
    import json
    from torko.enrich.subjects.subject_parents import RULE_BY, rule_rows
    tags = {7: {"tag": "Arrears"}, 8: {"tag": "Wages"}}
    rows = rule_rows([({"id": 1, "key": "1 2"}, [_linked(7, 0.2), _near(8, 0.3)], 0)], tags, 11)
    r = rows[0]
    assert (r["k"], r["t"], r["p"], r["by"], r["tsv"], r["w"]) == ("1 2", 7, 1.0, RULE_BY, 11, [])
    assert RULE_BY == "rule linked+nearest p1"
    assert [o["tag"] for o in json.loads(r["o"])] == ["Arrears", "Wages"]
    assert json.loads(r["raw"]) == {"by": "rule", "parent": "Arrears"}

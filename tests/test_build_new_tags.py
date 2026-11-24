from torko.enrich.tags.build_new_tags import (check_answers, check_decision, check_descriptions, check_domains, check_names,
                                    new_tags, review_rows, subject_id)


def dec(name="", decision="new", type_="topic", domain="Railways", edited=False, key="1 2", aliases=None, tag=None):
    return {"subject_key": key, "decision": decision, "tag": tag, "name": name, "type": type_, "domain": domain,
            "aliases": aliases, "edited": edited}


def test_two_decisions_of_one_name_make_one_tag_and_the_edited_row_wins():
    tags, problems = new_tags([dec("Andhra Pradesh Reorganisation Act", domain="Law, Justice and Constitution", key="1"),
                               dec("Andhra Pradesh Reorganisation Act", domain="Home Affairs and Law and Order",
                                   edited=True, key="2")])
    assert problems == [] and len(tags) == 1
    assert tags[0]["domain"] == "Home Affairs and Law and Order" and tags[0]["name_ids"] == ["2", "1"]


def test_two_different_values_without_an_edit_are_a_problem():
    _, problems = new_tags([dec("X", domain="Railways", key="1"), dec("X", domain="Defence", key="2")])
    assert problems == ["'X': two values for domain: ['Defence', 'Railways']"]


def test_a_missing_or_unknown_value_is_a_problem():
    _, problems = new_tags([dec("Road Infrastructure", type_=None, domain=None)])
    assert problems == ["'Road Infrastructure': no type", "'Road Infrastructure': no domain"]
    _, problems = new_tags([dec("Y", type_="thing")])
    assert problems == ["'Y': unknown type 'thing'"]
    assert check_domains([{"tag": "Z", "domain": "Nowhere"}], {"Railways"}) == ["'Z': unknown domain 'Nowhere'"]


def test_aliases_come_from_the_decision_and_other_decisions_make_no_tag():
    tags, _ = new_tags([dec("District Magistrate", type_="role", aliases="District Collector")])
    assert tags[0]["aliases"] == ["District Collector"]
    assert new_tags([dec("A", decision="existing", tag="Railways"), dec("B", decision="no")]) == ([], [])


def test_a_new_name_equal_to_a_name_or_alias_of_another_list_is_a_problem():
    other = [{"tag": "Finance Bill", "aliases": "Financial Bill"}, {"tag": "Mumbai City", "aliases": "-"}]
    tags = [{"tag": "Finance Bill"}, {"tag": "financial bill."}, {"tag": "Khetauri"}]
    assert check_names(tags, other) == ["'Finance Bill': equals the name or an alias of the tag 'Finance Bill'",
                                        "'financial bill.': equals the name or an alias of the tag 'Finance Bill'"]


def subj(key="1 2", near=("Railways", "Kendriya Vidyalayas")):
    return {"subject_key": key, "nearest": [(t, "topic", 0.3) for t in near]}


def ans(s, decision, tag="", name="", type_="", domain="", note=""):
    return {"subject": subject_id(s["subject_key"]), "decision": decision, "tag": tag, "name": name, "type": type_,
            "domain": domain, "note": note}


def test_a_good_answer_has_no_problem_and_clears_the_fields_of_another_decision():
    s = subj()
    rows, problems = check_answers([ans(s, "general", tag="Railways", name="x")], [s])
    assert problems == [] and rows[0]["tag"] is None and rows[0]["name"] is None
    rows, problems = check_answers([ans(s, "new", name="Cyclone Ockhi", type_="topic",
                                        domain="Disasters and Relief")], [s])
    assert problems == [] and rows[0]["name"] == "Cyclone Ockhi"


def test_an_existing_tag_must_be_one_of_the_nearest_tags():
    s = subj()
    _, problems = check_answers([ans(s, "existing", tag="Kendriya Vidyalayas")], [s])
    assert problems == []
    _, problems = check_answers([ans(s, "existing", tag="Schools")], [s])
    assert any("not one of its nearest tags" in p for p in problems)


def test_a_new_tag_needs_a_name_a_type_and_a_domain():
    s = subj()
    _, problems = check_answers([ans(s, "new", name="", type_="topic", domain="Railways")], [s])
    assert any("empty" in p for p in problems)
    _, problems = check_answers([ans(s, "new", name="X", type_="", domain="Railways")], [s])
    assert any("type or domain" in p for p in problems)


def test_answers_in_another_order_are_asked_again():
    a, b = subj("1"), subj("2")
    _, problems = check_answers([ans(b, "general"), ans(a, "general")], [a, b])
    assert problems


def line(review, decision="new", name="Kuki", model_name="Kuki Community", **kw):
    r = {"subject_key": "7839", "review": review, "decision": decision, "tag": "", "name": name, "type": "group",
         "domain": "Society and Communities", "aliases": "", "reason": "", "model_decision": "new", "model_tag": "",
         "model_name": model_name, "model_type": "group", "model_domain": "Society and Communities"}
    return {**r, **kw}


def test_review_rows_mark_an_edit_and_skip_an_open_line():
    rows, problems = review_rows([line("edit"), line(""), line("ok", name="Kuki Community"), line("no")])
    assert problems == []
    assert [(r["decision"], r["edited"]) for r in rows] == [("new", True), ("new", False), ("no", True)]
    assert rows[2]["name"] is None
    _, problems = review_rows([line("maybe")])
    assert problems == ["line 2: the review 'maybe' is not ok, edit, or no"]


def test_check_decision_wants_a_known_tag_and_a_full_new_tag():
    assert check_decision({"subject_key": "1", "decision": "existing", "tag": "Railways"}, {"Railways"}) == []
    assert check_decision({"subject_key": "1", "decision": "existing", "tag": "Rail"}, {"Railways"})
    assert check_decision({"subject_key": "1", "decision": "new", "name": "X", "type": "thing"}, set())


def test_each_tag_of_a_description_request_needs_one_description():
    got, problems = check_descriptions([{"tag": "A", "description": "  One   thing. "}], ["A", "B"])
    assert got == {"A": "One thing."} and problems == ["no description for 'B'"]


def test_the_loader_stops_when_the_tables_hold_no_new_tag(monkeypatch):
    import pytest
    from torko.enrich.tags import build_new_tags as b
    from torko.enrich.tags.load_tags import subject_tags
    monkeypatch.setattr(b, "tag_list", lambda conn: ([], []))
    with pytest.raises(SystemExit, match="holds no new tag"):
        subject_tags(None)

from torko.enrich.subjects.subject_carry import (CHANGED, FAR, GREW, KEPT, SAME, carry_subjects, classify_units, copy_keyed_rows,
                                   copy_pair_rows, growth_ok, unit_map)


def near(i, m):
    return 0.05


def far(i, m):
    return 0.2


def test_growth_limit_is_half_of_the_old_names():
    assert growth_ok(2, 1)
    assert not growth_ok(2, 2)
    assert growth_ok(10, 5)
    assert not growth_ok(10, 6)


def test_unchanged_unit_is_same():
    r = classify_units([[1, 2]], [[1, 2]], near)
    assert r[0]["status"] == SAME and r[0]["old"] == 0


def test_unit_that_gains_one_close_new_name_is_kept():
    r = classify_units([[1, 2]], [[1, 2, 9]], near)
    assert r[0]["status"] == KEPT and r[0]["added"] == [(9, 0.05)]


def test_unit_that_gains_a_far_name_goes_again():
    assert classify_units([[1, 2]], [[1, 2, 9]], far)[0]["status"] == FAR


def test_the_limit_compares_with_the_centre_distance():
    dist = {9: 0.05, 8: 0.15}
    r = classify_units([[1, 2, 3, 4]], [[1, 2, 3, 4, 8, 9]], lambda i, m: dist[m])
    assert r[0]["status"] == FAR


def test_unit_that_grows_by_more_than_half_goes_again():
    assert classify_units([[1, 2]], [[1, 2, 8, 9]], near)[0]["status"] == GREW


def test_merge_of_two_old_units_is_changed():
    assert classify_units([[1, 2], [3, 4]], [[1, 2, 3, 4]], near)[0]["status"] == CHANGED


def test_unit_that_takes_a_name_of_another_old_unit_is_changed():
    assert classify_units([[1, 2, 3], [4, 5]], [[1, 2, 3, 4]], near)[0]["status"] == CHANGED


def test_split_parts_of_an_old_unit_are_changed():
    r = classify_units([[1, 2, 3, 4]], [[1, 2], [3, 4, 9]], near)
    assert [x["status"] for x in r] == [CHANGED, CHANGED]


def test_new_unit_of_new_names_is_changed():
    assert classify_units([[1, 2]], [[8, 9]], near)[0]["status"] == CHANGED


def test_unit_map_holds_same_and_kept_only():
    old, new = [[1, 2], [3, 4], [5, 6]], [[1, 2], [3, 4, 9], [5, 6, 7]]
    res = classify_units(old, new, lambda i, m: 0.2 if m == 7 else 0.05)
    assert unit_map(old, new, res) == {"1 2": "1 2", "3 4": "3 4 9"}


def test_subject_of_kept_units_gets_the_new_key():
    old_units = [[1, 2], [3, 4]]
    umap = {"1 2": "1 2", "3 4": "3 4 9"}
    smap, why = carry_subjects({"1 2 3 4": [1, 2, 3, 4]}, old_units, umap)
    assert smap == {"1 2 3 4": "1 2 3 4 9"} and why["kept"] == 1


def test_subject_with_a_changed_unit_has_no_new_key():
    smap, why = carry_subjects({"1 2 3 4": [1, 2, 3, 4]}, [[1, 2], [3, 4]], {"1 2": "1 2"})
    assert smap == {} and why["a unit changed"] == 1


def test_subject_growth_limit_applies_to_the_whole_subject():
    umap = {"1 2": "1 2 8", "3 4": "3 4 9"}
    smap, why = carry_subjects({"1 2 3 4": [1, 2, 3, 4]}, [[1, 2], [3, 4]], umap, max_growth=0.25)
    assert smap == {} and why["grew too much"] == 1


def test_pair_rows_are_copied_under_new_keys_and_old_rows_stay():
    rows = [{"name_ids_a": "1 2", "name_ids_b": "3 4", "confidence": "high"},
            {"name_ids_a": "1 2", "name_ids_b": "5 6", "confidence": "low"}]
    out = copy_pair_rows(rows, {"1 2": "1 2", "3 4": "3 4 9"})
    assert out == [{"name_ids_a": "1 2", "name_ids_b": "3 4 9", "confidence": "high"}]


def test_pair_row_with_both_keys_unchanged_is_not_copied():
    assert copy_pair_rows([{"name_ids_a": "1 2", "name_ids_b": "3 4"}], {"1 2": "1 2", "3 4": "3 4"}) == []


def test_keyed_row_is_not_copied_over_an_existing_key():
    rows = [{"name_ids": "1 2", "label": "A"}, {"name_ids": "1 2 9", "label": "B"}]
    assert copy_keyed_rows(rows, {"1 2": "1 2 9"}) == []
    assert copy_keyed_rows(rows[:1], {"1 2": "1 2 9"}) == [{"name_ids": "1 2 9", "label": "A"}]


def test_each_copied_pair_answer_keeps_its_question_and_decision_and_names_the_old_pair():
    from torko.enrich.subjects.subject_carry import copy_answer_rows
    rows = [{"name_ids_a": "1 2", "name_ids_b": "3", "question": "join", "decision": "same", "confidence": "high"},
            {"name_ids_a": "1 2", "name_ids_b": "3", "question": "chain", "decision": "different", "confidence": "low"},
            {"name_ids_a": "5", "name_ids_b": "6", "question": "join", "decision": "same", "confidence": "high"}]
    out = copy_answer_rows(rows, {"1 2": "1 2 9", "3": "3", "5": "5", "6": "6"})
    assert sorted((r["question"], r["decision"]) for r in out) == [("chain", "different"), ("join", "same")]
    assert all(r["name_ids_a"] == "1 2 9" and r["name_ids_b"] == "3" and r["carried_from"] == "1 2|3" for r in out)


def test_a_copied_label_names_the_old_subject_key():
    from torko.enrich.subjects.subject_carry import copied_labels
    rows = [{"subject_key": "1 2", "label": "Dues", "source": "llm"}, {"subject_key": "3 4", "label": "Fares", "source": "llm"}]
    copies, olds = copied_labels(rows, {"1 2": "1 2 9", "3 4": "3 4"})
    assert copies == [{"subject_key": "1 2 9", "label": "Dues", "source": "llm"}] and olds == ["1 2"]


def test_centre_is_the_normalised_mean_of_the_unit_vectors():
    import numpy as np
    from torko.enrich.subjects.subject_carry import centres
    mat = np.array([[1.0, 0.0], [0.0, 1.0], [1.0, 0.0]], dtype=np.float32)
    cen = centres([[10, 20], [30]], mat, [10, 20, 30])
    assert np.allclose(cen[0], [2 ** -0.5, 2 ** -0.5])
    assert np.allclose(cen[1], [1.0, 0.0])


def test_the_review_of_a_subject_that_only_gained_close_names_is_copied_to_the_new_key():
    import pytest
    from sqlalchemy import text
    from torko.db.engine import get_engine
    from torko.enrich.subjects.subject_carry import add_review_copies
    try:
        conn = get_engine().connect()
    except Exception as exc:  # no database on this machine
        pytest.skip(f"no database: {exc!s:.80}")
    with conn:
        trans = conn.begin()
        try:
            rows = {t: [dict(r._mapping) for r in conn.execute(text(
                f"SELECT * FROM pipeline.{t} WHERE subject_key = '7839' ORDER BY id DESC LIMIT 1"))]
                for t in ("new_tag_answers", "new_tag_decisions")}
            if not all(rows.values()):
                pytest.skip("no stored review of the subject 7839")
            smap = {"7839": "7839 999999999"}
            copies = {t: [dict(x, carried_from="7839") for x in copy_keyed_rows(rs, smap, "subject_key")]
                      for t, rs in rows.items()}
            assert add_review_copies(conn, copies) == 2
            got = conn.execute(text("""SELECT a.prompt_version, a.carried_from, d.name, d.carried_from
                FROM pipeline.new_tag_answers a JOIN pipeline.new_tag_decisions d USING (subject_key)
                WHERE subject_key = '7839 999999999'""")).one()
            assert got == ("carry", "7839", rows["new_tag_decisions"][0]["name"], "7839")
        finally:
            trans.rollback()

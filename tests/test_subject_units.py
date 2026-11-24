from torko.enrich.subjects.subject_answers import check_unit_rows, unit_record


def test_good_set_has_no_problem():
    rows = [{"name_ids": "3 12", "subject_key": "3 7 12"}, {"name_ids": "7", "subject_key": "3 7 12"},
            {"name_ids": "5", "subject_key": "5"}]
    assert check_unit_rows(rows) == []


def test_unsorted_key_is_a_problem():
    problems = check_unit_rows([{"name_ids": "12 3", "subject_key": "3 12"}])
    assert any("not sorted" in p for p in problems)


def test_name_in_two_units_is_a_problem():
    rows = [{"name_ids": "3 12", "subject_key": "3 12"}, {"name_ids": "3", "subject_key": "3"}]
    assert any("two units" in p for p in check_unit_rows(rows))


def test_units_that_do_not_give_the_subject_key_are_a_problem():
    rows = [{"name_ids": "3", "subject_key": "3 12"}]
    assert any("do not give its names" in p for p in check_unit_rows(rows))


def test_unit_record_gives_the_units_and_the_subjects():
    rows = [{"name_ids": "3 12", "subject_key": "3 7 12"}, {"name_ids": "7", "subject_key": "3 7 12"}]
    units, subjects = unit_record(rows)
    assert units == [[3, 12], [7]]
    assert subjects == {"3 7 12": [3, 7, 12]}

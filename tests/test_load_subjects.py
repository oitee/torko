from torko.enrich.subjects.load_subjects import subject_rows, subject_units
from torko.enrich.subjects.subject_answers import check_unit_rows, unit_rows


def test_subject_rows_sort_the_name_ids_into_the_key():
    final = [{"subject_id": "S1", "label": "Wage arrears", "label_source": "llm", "parent_tag": "Arrears",
              "n_names": "2", "n_speeches": "7", "n_debates": "7"}]
    rows = subject_rows(final, {"S1": ["12", "3"]})
    assert rows[0]["key"] == "3 12" and rows[0]["names"] == [3, 12]


def test_subject_rows_ignore_the_vote_parent_of_the_file():
    final = [{"subject_id": "S1", "label": "X", "label_source": "auto", "parent_tag": "Arrears",
              "n_names": "1", "n_speeches": "1", "n_debates": "1"}]
    assert "parent" not in subject_rows(final, {"S1": ["5"]})[0]


def test_subject_units_key_each_subject_by_the_names_of_its_units():
    final = [{"subject_id": "S1"}, {"subject_id": "S2"}]
    units = subject_units(final, {"S1": "3 12 | 7", "S2": "5"})
    assert units == {"3 7 12": ["3 12", "7"], "5": ["5"]}


def test_subject_units_give_one_good_row_for_each_unit():
    rows = unit_rows(subject_units([{"subject_id": "S1"}], {"S1": "3 12 | 7"}))
    assert rows == [{"name_ids": "3 12", "subject_key": "3 7 12"}, {"name_ids": "7", "subject_key": "3 7 12"}]
    assert check_unit_rows(rows) == []

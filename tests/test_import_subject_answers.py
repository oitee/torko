from scripts.import_subject_answers import carried_original, file_rows, restore


def test_each_file_gives_its_question_and_decision_and_the_pair_in_byte_order():
    row = {"name_ids_a": "9", "name_ids_b": "10 12", "centre_distance": "0.05", "confidence": "high"}
    assert file_rows("joins_v1.tsv", [row])[0] == {"name_ids_a": "10 12", "name_ids_b": "9", "question": "join",
                                                   "decision": "same", "confidence": "high",
                                                   "centre_distance": 0.05, "imported_from": "joins_v1.tsv"}
    assert file_rows("join_differents_v1.tsv", [row])[0]["decision"] == "different"
    cannot = file_rows("cannot_links_v1.tsv", [dict(row, source="chain", centre_distance="")])[0]
    assert (cannot["question"], cannot["decision"], cannot["centre_distance"]) == ("chain", "different", None)
    assert file_rows("chain_sames_v1.tsv", [dict(row, source="chain")])[0]["question"] == "chain"


def _row(a, b, conf, decision="same", question="join"):
    return {"name_ids_a": a, "name_ids_b": b, "question": question, "decision": decision, "confidence": conf}


def test_a_reused_value_comes_back_from_the_same_pair_first():
    rows, same_pair, carried, lost = restore([_row("1", "2", "reused")], [_row("1", "2", "low"), _row("1", "2", "high")])
    assert rows[0]["confidence"] == "low" and (same_pair, carried, lost) == (1, 0, 0)


def test_a_reused_copy_takes_the_value_of_the_one_older_pair_with_part_of_its_names():
    history = [_row("1 5", "2", "high"), _row("1", "3", "low"), _row("1", "2", "low", decision="different")]
    rows, same_pair, carried, lost = restore([_row("1 5 7", "2 8", "reused")], history)
    assert rows[0]["confidence"] == "high" and rows[0]["carried_from"] == "1 5|2"
    assert (same_pair, carried, lost) == (0, 1, 0)


def test_two_possible_originals_with_different_values_give_no_value():
    history = [_row("1", "2", "high"), _row("5", "2", "low")]
    assert carried_original(_row("1 5", "2", "reused"), history) is None
    rows, _, _, lost = restore([_row("1 5", "2", "reused")], history)
    assert rows[0]["confidence"] is None and lost == 1

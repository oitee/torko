from scripts.subject_join import join_units, unit_line, weighted_pr


def test_unit_line_shows_at_most_twelve_names():
    names = [(f"n{i}", 20 - i) for i in range(14)]
    line = unit_line(names)
    assert line.startswith("n0 (20); n1 (19)")
    assert line.endswith("(+2 more names)")
    assert "n12" not in line


def test_join_units_joins_the_nearest_pairs_first_and_respects_the_size_limit():
    subjects = join_units(3, [(0, 1, 0.05), (1, 2, 0.06)], sizes=[10, 10, 25], max_joined=30)
    assert sorted(sorted(s) for s in subjects) == [[0, 1], [2]]


def test_join_units_chains_when_the_size_allows():
    subjects = join_units(3, [(0, 1, 0.05), (1, 2, 0.06)], sizes=[2, 2, 2], max_joined=40)
    assert [sorted(s) for s in subjects] == [[0, 1, 2]]


def test_weighted_pr_uses_the_band_weights():
    gold = [("P1", 0.05, True, 1.0), ("P2", 0.15, False, 10.0), ("P3", 0.15, True, 10.0)]
    r = weighted_pr(gold, lambda pid, d: d < 0.10)
    assert r == {"precision": 1.0, "recall": round(1 / 11, 3)}
    r = weighted_pr(gold, lambda pid, d: True)
    assert r["precision"] == round(11 / 21, 3)


def _r(a, b, decision, question="join", dist=None):
    return {"name_ids_a": a, "name_ids_b": b, "question": question, "decision": decision, "confidence": "high",
            "centre_distance": dist}


def test_stored_answers_find_units_by_their_name_ids_and_skip_lost_units():
    from scripts.subject_join import unit_key, unit_pairs
    units = [[5, 3], [9], [7, 8]]
    assert unit_key(units[0]) == "3 5"
    rows = [_r("3 5", "9", "same", dist=0.1), _r("1 2", "7 8", "same")]
    assert [(a, b) for a, b, _ in unit_pairs(units, rows)] == [(0, 1)]


def test_a_cannot_link_stops_a_chain_join():
    pairs = [(0, 1, 0.05), (1, 2, 0.06)]
    subjects = join_units(3, pairs, sizes=[2, 2, 2], cannot={frozenset((0, 2))})
    assert sorted(sorted(s) for s in subjects) == [[0, 1], [2]]


def test_a_cannot_link_between_other_subjects_does_not_matter():
    subjects = join_units(4, [(0, 1, 0.05)], sizes=[1, 1, 1, 1], cannot={frozenset((2, 3))})
    assert sorted(sorted(s) for s in subjects) == [[0, 1], [2], [3]]



def test_the_final_label_prefers_an_llm_label_for_the_exact_name_set():
    from scripts.subject_join import choose_final_label, name_key
    assert name_key("12 3 7") == "3 7 12"
    labels = {"3 7": ("Sugarcane farmers' arrears", "llm")}
    assert choose_final_label("3 7", 2, "Sugarcane farmers' dues", labels) == ("Sugarcane farmers' arrears", "llm")
    assert choose_final_label("3 8", 2, "Wage arrears", labels) == ("Wage arrears", "auto")
    assert choose_final_label("9", 1, "Cheque bouncing", labels) == ("Cheque bouncing", "name")


def test_job_files_name_the_output_file_relative_to_the_job_folder(tmp_path):
    from scripts.subject_join import write_jobs
    assert write_jobs(tmp_path, [("C1", "A: x\nB: y")], "PAIR") == 1
    lines = (tmp_path / "jobs" / "j0001.txt").read_text(encoding="utf-8").splitlines()
    assert lines[1] == "Write one JSON line per pair, in this order, to out/j0001.out.jsonl"


def test_known_answers_read_the_table_rows_and_a_different_answer_wins():
    from scripts.subject_join import known_answers
    units = [[5, 3], [9], [7, 8], [4]]
    rows = [_r("3 5", "9", "same"), _r("4", "7 8", "same"), _r("4", "7 8", "different", "chain"), _r("1 2", "9", "same")]
    assert known_answers(units, rows) == {frozenset((0, 1)): "same", frozenset((2, 3)): "different"}
    assert known_answers(units, []) == {}


def test_chain_steps_skip_chain_answers_and_every_different_answer():
    from scripts.subject_join import chain_answered
    units = [[1], [2], [4, 3], [5]]
    rows = [_r("1", "3 4", "different"), _r("2", "3 4", "same", "chain"), _r("1", "5", "same"), _r("9", "10", "same", "chain")]
    assert chain_answered(units, rows) == {frozenset((0, 2)), frozenset((1, 2))}


def test_each_different_answer_blocks_a_join_and_only_join_sames_join():
    from scripts.subject_join import cannot_links, llm_same_pairs
    units = [[1], [2], [3]]
    rows = [_r("1", "2", "same", dist=0.05), _r("2", "3", "same", "chain"), _r("1", "3", "different", "chain"),
            _r("2", "3", "different")]
    assert cannot_links(units, rows) == {frozenset((0, 2)), frozenset((1, 2))}
    assert llm_same_pairs(units, rows) == [(0, 1, 0.05)]


def test_ask_skips_the_answered_pairs_in_a_fixed_order():
    from scripts.subject_join import pending_pairs
    cand = [{"pair_id": f"P{i}", "unit_a": str(i), "unit_b": str(i + 1)} for i in range(10)]
    todo = pending_pairs(cand, {frozenset((0, 1)): "same"})
    assert len(todo) == 9 and "P0" not in {r["pair_id"] for r in todo}
    assert todo == pending_pairs(cand, {frozenset((0, 1)): "same"})


def test_the_chain_step_asks_only_unjudged_pairs_inside_chains_of_three_or_more():
    from scripts.subject_join import chain_pairs
    units = [[1], [2], [3], [4], [5]]
    info = {m: (f"n{m}", "topic", None) for m in range(1, 6)}
    rows = [_r("1", "2", "same", dist=0.05), _r("2", "3", "same", dist=0.06), _r("3", "4", "same", dist=0.07),
            _r("1", "4", "different", "chain")]
    pairs = chain_pairs(units, info, {1: 3}, judged={(0, 1)}, rows=rows)
    ids = [p["pair_id"] for p in pairs]
    assert ids == ["C0_2", "C1_2", "C1_3", "C2_3"]   # (0, 1) is judged, (0, 3) has an answer, unit 4 is in no chain
    assert pairs[0]["names_a"] == "n1 (3)" and pairs[0]["centre_distance"] == ""


def test_a_chain_answer_becomes_a_table_row_with_no_distance():
    from scripts.subject_join import answer_table_rows
    rows = answer_table_rows([[1], [2]], {"C0_1": {"unit_a": "0", "unit_b": "1", "centre_distance": ""}},
                             {"C0_1": {"decision": "different", "confidence": "low"}}, "chain")
    assert rows == [{"name_ids_a": "1", "name_ids_b": "2", "question": "chain", "decision": "different",
                     "confidence": "low", "centre_distance": None}]


def test_the_answers_of_ask_become_table_rows_keyed_by_name_ids():
    from scripts.subject_join import answer_table_rows
    units = [[5, 3], [9], [7]]
    cand = {"P1": {"unit_a": "1", "unit_b": "0", "centre_distance": "0.05"},
            "P2": {"unit_a": "1", "unit_b": "2", "centre_distance": "0.09"}}
    answers = {"P1": {"decision": "different", "confidence": "high"}, "P3": {"decision": "same", "confidence": "low"}}
    assert answer_table_rows(units, cand, answers) == [
        {"name_ids_a": "3 5", "name_ids_b": "9", "question": "join", "decision": "different", "confidence": "high",
         "centre_distance": 0.05}]


def test_merge_labels_keeps_old_labels_and_a_new_label_wins():
    from scripts.subject_join import merge_labels
    labels, kept = merge_labels({"1 2": ("New", "llm")}, {"1 2": ("Old", "llm"), "3 4": ("Other", "llm")})
    assert kept == 1
    assert labels == {"1 2": ("New", "llm"), "3 4": ("Other", "llm")}


def label_files(tmp_path, monkeypatch):
    import scripts.subject_join as sj
    results, data = tmp_path / "results", tmp_path / "data"
    results.mkdir()
    data.mkdir()
    monkeypatch.setattr(sj, "RESULTS", results)
    monkeypatch.setattr(sj, "LABELS", data / "labels.tsv")
    monkeypatch.setattr(sj, "LABEL_SUBJECTS", results / "label_subjects.tsv")
    (results / "subjects_v1.tsv").write_text(
        "subject_id\tn_names\tnames\tname_ids\n"
        "S00001\t2\tDues (5) | Arrears (3)\t7 3\n"
        "S00002\t2\tRail fare (4) | Train fare (2)\t5 9\n"
        "S00003\t1\tCheque bouncing (2)\t8\n", encoding="utf-8")
    (data / "labels.tsv").write_text("name_ids\tlabel\tsource\n5 9\tRailway fares\tllm\n1 2\tLost subject\tllm\n",
                                     encoding="utf-8")
    return sj, results, data


def test_label_jobs_skip_subjects_with_a_stored_label(tmp_path, monkeypatch):
    import argparse
    sj, results, _ = label_files(tmp_path, monkeypatch)
    sj.label_jobs(argparse.Namespace(folder=tmp_path / "jobs"))
    assert (results / "label_subjects.tsv").read_text().splitlines() == ["subject_id\tname_ids", "S00001\t3 7"]
    assert (tmp_path / "jobs" / "jobs" / "j0001.txt").read_text().startswith("SUBJECTS: S00001\n")


def test_labels_ingest_reads_the_job_subjects_and_keeps_the_old_labels(tmp_path, monkeypatch):
    import argparse
    import json
    sj, results, data = label_files(tmp_path, monkeypatch)
    sj.label_jobs(argparse.Namespace(folder=tmp_path / "jobs"))
    (results / "subjects_v1.tsv").write_text("subject_id\tn_names\tnames\tname_ids\n", encoding="utf-8")
    (tmp_path / "jobs" / "out" / "j0001.out.jsonl").write_text(json.dumps({"subject": "S00001", "label": "Dues"}) + "\n")
    sj.labels_ingest(argparse.Namespace(folder=tmp_path / "jobs", relabels=None))
    assert (data / "labels.tsv").read_text().splitlines() == [
        "name_ids\tlabel\tsource", "1 2\tLost subject\tllm", "3 7\tDues\tllm", "5 9\tRailway fares\tllm"]

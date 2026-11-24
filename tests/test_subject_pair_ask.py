import json

import pytest

from torko.enrich.subjects.subject_join import agreement, stored_sample
from torko.enrich.subjects.subject_pair_ask import (JOIN_PROMPT, PROMPTS, batches, check_decision_answer, check_llm_answers,
                                      pair_block, read_done, rules_text)


def test_a_pair_block_holds_the_id_and_both_groups():
    assert pair_block("R0001", "Dues (3)", "Arrears (2)") == "<<<PAIR R0001>>>\nA: Dues (3)\nB: Arrears (2)\n<<<END R0001>>>\n"


def test_batches_keep_the_order_and_the_last_short_batch():
    assert batches([1, 2, 3, 4, 5], 2) == [[1, 2], [3, 4], [5]]


def test_a_full_llm_answer_in_the_order_of_the_request_passes():
    rows, problems = check_llm_answers([{"pair": "R1", "decision": "same", "confidence": "high"},
                                        {"pair": "R2", "decision": "different", "confidence": "low"}], ["R1", "R2"])
    assert problems == [] and [r["decision"] for r in rows] == ["same", "different"]


@pytest.mark.parametrize("answers", [
    [{"pair": "R1", "decision": "same", "confidence": "high"}],                                   # a pair is missing
    [{"pair": "R2", "decision": "same", "confidence": "high"},
     {"pair": "R1", "decision": "same", "confidence": "high"}],                                   # another order
    [{"pair": "R1", "decision": "same", "confidence": "high"},
     {"pair": "R9", "decision": "same", "confidence": "high"}],                                   # an unknown pair
    [{"pair": "R1", "decision": "maybe", "confidence": "high"},
     {"pair": "R2", "decision": "same", "confidence": "high"}],                                   # an unknown decision
    [{"pair": "R1", "decision": "same", "confidence": "medium"},
     {"pair": "R2", "decision": "same", "confidence": "high"}],                                   # an unknown confidence
])
def test_a_bad_llm_answer_is_asked_again(answers):
    _, problems = check_llm_answers(answers, ["R1", "R2"])
    assert problems


def test_the_decision_model_says_same_from_half_the_probability():
    row, problems = check_decision_answer("R1", {"same": 0.5, "different": 0.5})
    assert problems == [] and row == {"pair": "R1", "decision": "same", "p_same": 0.5}
    row, _ = check_decision_answer("R1", {"same": 0.12, "different": 0.88})
    assert row["decision"] == "different"


def test_probabilities_that_do_not_add_up_to_one_are_asked_again():
    _, problems = check_decision_answer("R1", {"same": 0.3, "different": 0.3})
    assert problems


def test_the_rules_for_the_decision_model_leave_out_the_answer_format():
    rules = rules_text((PROMPTS / JOIN_PROMPT).read_text(encoding="utf-8"))
    assert rules.startswith("## The background") and "## Rules" in rules and "## The answer" not in rules


def test_read_done_gives_the_last_line_of_each_pair_and_accepts_a_missing_file(tmp_path):
    path = tmp_path / "answers.jsonl"
    assert read_done(path) == {}
    path.write_text(json.dumps({"pair": "R1", "decision": "same"}) + "\n\n" + json.dumps({"pair": "R2", "decision": "different"}) + "\n")
    assert set(read_done(path)) == {"R1", "R2"}


def test_the_sample_takes_half_of_each_decision_and_never_a_reused_row():
    rows = {"same": [{"name_ids_a": str(i), "confidence": "reused" if i < 50 else "high"} for i in range(100)],
            "different": [{"name_ids_a": str(i), "confidence": "low"} for i in range(100)]}
    drawn = stored_sample(rows, 10)
    assert sum(r["stored_decision"] == "same" for r in drawn) == 5
    assert all(r["confidence"] != "reused" for r in drawn)
    assert drawn == stored_sample(rows, 10)


def test_agreement_counts_each_stored_class_and_lists_each_difference():
    pairs = [{"pair_id": "R1", "stored_decision": "same", "stored_confidence": "high"},
             {"pair_id": "R2", "stored_decision": "same", "stored_confidence": "high"},
             {"pair_id": "R3", "stored_decision": "different", "stored_confidence": "low"},
             {"pair_id": "R4", "stored_decision": "different", "stored_confidence": "low"}]
    answers = {"R1": {"decision": "same"}, "R2": {"decision": "different"}, "R3": {"decision": "different"}}
    counts, differ = agreement(pairs, answers)
    assert counts == {("same", "high"): (2, 1), ("different", "low"): (1, 1)}
    assert [d["pair_id"] for d in differ] == ["R2"]


def test_the_sample_leaves_out_the_pairs_of_an_earlier_run():
    rows = {"same": [{"name_ids_a": str(i), "name_ids_b": "x", "confidence": "high"} for i in range(4)],
            "different": [{"name_ids_a": str(i), "name_ids_b": "y", "confidence": "high"} for i in range(4)]}
    drawn = stored_sample(rows, 8, exclude={frozenset(("0", "x")), frozenset(("1", "y"))})
    keys = {frozenset((r["name_ids_a"], r["name_ids_b"])) for r in drawn}
    assert len(drawn) == 6 and frozenset(("0", "x")) not in keys and frozenset(("1", "y")) not in keys


def test_the_limit_table_counts_the_kept_answers_of_each_stored_decision():
    from torko.enrich.subjects.subject_join import limit_table
    pairs = [{"pair_id": "R1", "stored_decision": "same"}, {"pair_id": "R2", "stored_decision": "different"},
             {"pair_id": "R3", "stored_decision": "same"}]
    answers = {"R1": {"p_same": 0.9}, "R2": {"p_same": 0.6}, "R3": {"decision": "same"}}
    assert limit_table(pairs, answers, (0.5, 0.7)) == [(0.5, 1, 1, 0, 2), (0.7, 2, 1, 1, 2)]


def test_each_thinking_level_gets_its_own_answer_file():
    from torko.enrich.subjects.subject_join import answer_file_name
    assert answer_file_name("llm") == "answers_llm.jsonl"
    assert answer_file_name("llm", "low") == "answers_llm-low.jsonl"
    assert answer_file_name("llm", None, "chain_v2.md") == "answers_llm-chain_v2.jsonl"
    assert answer_file_name("llm", "low", "chain_v2.md") == "answers_llm-low-chain_v2.jsonl"
    with pytest.raises(SystemExit):
        answer_file_name("decision", "low")


class _Reply:
    status_code = 200

    def json(self):
        return {"candidates": [{"content": {"parts": [{"text": "{\"answers\": []}"}]}}], "usageMetadata": {}}


def test_the_llm_call_sends_the_thinking_level_only_when_one_is_given(monkeypatch):
    from torko.llm import client as llm
    sent = []
    monkeypatch.setattr(llm.requests, "post", lambda url, json, headers, timeout: sent.append(json) or _Reply())
    llm.generate("m", "system", "body", "key", {"type": "object"})
    llm.generate("m", "system", "body", "key", {"type": "object"}, thinking="low")
    assert "thinkingConfig" not in sent[0]["generationConfig"]
    assert sent[1]["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "low"}
    with pytest.raises(ValueError):
        llm.generate("m", "system", "body", "key", {"type": "object"}, thinking="minimal")


def test_a_pair_is_stored_in_byte_order():
    from torko.enrich.subjects.subject_answers import ordered
    assert ordered("9", "10 12") == ("10 12", "9")
    assert ordered("10 12", "9") == ("10 12", "9")
    with pytest.raises(ValueError):
        ordered("5", "5")


def test_a_bad_row_never_goes_into_the_table():
    from torko.enrich.subjects.subject_answers import check_row
    good = {"name_ids_a": "3 5", "name_ids_b": "9", "question": "join", "decision": "same", "confidence": "high"}
    assert check_row(good) == []
    assert check_row(dict(good, name_ids_a="5 3"))                  # not sorted
    assert check_row(dict(good, name_ids_a="3 x"))                  # not a name ID
    assert check_row(dict(good, name_ids_b="3 5"))                  # the same group twice
    assert check_row(dict(good, question="label"))
    assert check_row(dict(good, decision="maybe"))
    assert check_row(dict(good, confidence="reused"))
    assert check_row(dict(good, confidence=None)) == []


def test_a_different_answer_wins_over_a_same_answer_of_the_same_pair():
    from torko.enrich.subjects.subject_answers import decisions
    rows = [{"name_ids_a": "1", "name_ids_b": "2", "decision": "same"},
            {"name_ids_a": "1", "name_ids_b": "2", "decision": "different"},
            {"name_ids_a": "1", "name_ids_b": "2", "decision": "same"},
            {"name_ids_a": "3", "name_ids_b": "4", "decision": "same"}]
    assert decisions(rows) == {frozenset(("1", "2")): "different", frozenset(("3", "4")): "same"}


def test_each_subject_prompt_has_the_rules_and_the_answer_format():
    for name in ("join_v1.md", "chain_v2.md"):
        text = (PROMPTS / name).read_text(encoding="utf-8")
        assert "## Rules" in text and "## The answer" in text and "`answers`" in text
        assert rules_text(text).startswith("## The background")


def test_a_full_label_answer_in_the_order_of_the_request_passes_and_is_cleaned():
    from torko.enrich.subjects.subject_label_ask import check_labels
    rows, problems = check_labels([{"subject": "S1", "label": "  Sugarcane  farmers' arrears "},
                                   {"subject": "S2", "label": "GST compensation to states"}], ["S1", "S2"])
    assert problems == [] and rows[0]["label"] == "Sugarcane farmers' arrears"


@pytest.mark.parametrize("answers", [
    [{"subject": "S1", "label": "A"}],                                            # a subject is missing
    [{"subject": "S2", "label": "A"}, {"subject": "S1", "label": "B"}],           # another order
    [{"subject": "S1", "label": "  "}, {"subject": "S2", "label": "B"}],          # an empty label
    [{"subject": "S1", "label": "x" * 151}, {"subject": "S2", "label": "B"}],     # too long
    [{"subject": "S1", "label": "A\tB"}, {"subject": "S2", "label": "B"}],        # a tab
    [{"subject": "S1", "label": "A\nB"}, {"subject": "S2", "label": "B"}],        # a line break
])
def test_a_bad_label_answer_is_asked_again(answers):
    from torko.enrich.subjects.subject_label_ask import check_labels
    assert check_labels(answers, ["S1", "S2"])[1]


def test_the_label_prompt_has_the_rules_and_the_answer_format():
    from torko.enrich.subjects.subject_label_ask import LABEL_PROMPT, subject_block
    text = (PROMPTS / LABEL_PROMPT).read_text(encoding="utf-8")
    assert "## A good label" in text and "## The answer" in text and "`labels`" in text
    assert subject_block("S1", "Dues (3)") == "<<<SUBJECT S1>>>\nNames: Dues (3)\n<<<END S1>>>\n"


def test_read_done_reads_another_id_field(tmp_path):
    path = tmp_path / "labels.jsonl"
    path.write_text(json.dumps({"subject": "S1", "label": "A"}) + "\n")
    assert read_done(path, "subject") == {"S1": {"subject": "S1", "label": "A"}}


def test_a_bad_label_row_never_goes_into_the_table():
    from torko.enrich.subjects.subject_answers import check_label_row
    good = {"subject_key": "3 5", "label": "Civilian awards", "source": "llm"}
    assert check_label_row(good) == []
    assert check_label_row(dict(good, subject_key="5 3"))
    assert check_label_row(dict(good, subject_key="5"))           # a subject with one name gets no stored label
    assert check_label_row(dict(good, label=" "))
    assert check_label_row(dict(good, label="A\tB"))
    assert check_label_row(dict(good, source="carry"))


def test_the_newest_label_of_a_subject_wins():
    from torko.enrich.subjects.subject_answers import latest_labels
    rows = [{"subject_key": "1 2", "label": "Old", "source": "llm"}, {"subject_key": "3 4", "label": "X", "source": "llm"},
            {"subject_key": "1 2", "label": "New", "source": "llm_relabel"}]
    assert latest_labels(rows) == {"1 2": ("New", "llm_relabel"), "3 4": ("X", "llm")}

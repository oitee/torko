"""The stage of each debate in the daily update job (src/torko/jobs/status.py) and the token guard (jobs/guard.py).

The database tests run inside one transaction and roll it back, so they leave no row. They are skipped when no
database answers.
"""
import pytest
from sqlalchemy import text

from torko.jobs import guard, status


def test_each_stage_works_on_the_stage_before_it():
    assert status.previous("parsed") == "fetched"
    assert status.previous("summarised") == "named"
    assert status.previous("published") == "stances"
    with pytest.raises(ValueError):
        status.previous("fetched")
    with pytest.raises(ValueError):
        status.previous("needs review")


@pytest.fixture
def conn():
    from torko.db.engine import get_engine
    try:
        c = get_engine().connect()
    except Exception as exc:  # no database on this machine
        pytest.skip(f"no database: {exc!s:.80}")
    trans = c.begin()
    yield c
    trans.rollback()
    c.close()


def two_debates(conn) -> tuple[int, int]:
    a, b = conn.execute(text("SELECT id FROM debates ORDER BY id DESC LIMIT 2")).scalars()
    return a, b


def test_a_debate_from_before_the_job_gets_no_row(conn):
    run = status.start_run(conn)
    assert status.register_new(conn, run) == 0   # every stored debate was fetched before this run started
    assert status.pending_debates(conn, "parsed") == []


def test_a_new_start_marks_a_running_run_as_failed(conn):
    first = status.start_run(conn)
    second = status.start_run(conn)
    assert status.current_run(conn) == second
    assert conn.execute(text("SELECT status FROM update_runs WHERE id = :i"), {"i": first}).scalar() == "failed"


def test_the_summary_check_holds_a_debate_with_a_speech_with_no_summary(conn):
    run = status.start_run(conn)
    complete, incomplete = two_debates(conn)
    conn.execute(text("INSERT INTO debate_update_status (debate_id, run_id, status) VALUES (:a, :r, 'named'), (:b, :r, 'named')"),
                 {"a": complete, "b": incomplete, "r": run})
    person = conn.execute(text("SELECT id FROM persons LIMIT 1")).scalar()
    conn.execute(text("""INSERT INTO speeches (debate_id, person_id, seq_start, seq_end, turn_count, interruption_count,
                                               word_count, char_count)
                         VALUES (:d, :p, -1, -1, 1, 0, 120, 700)"""), {"d": incomplete, "p": person})
    assert sorted(status.pending_debates(conn, "summarised")) == sorted([complete, incomplete])

    moved, held = status.advance(conn, "summarised")

    assert (moved, held) == (1, [incomplete])
    assert status.pending_debates(conn, "tagged") == [complete]
    assert status.pending_debates(conn, "summarised") == [incomplete]   # the next run tries it again


def test_a_debate_in_review_is_selected_by_no_step(conn):
    run = status.start_run(conn)
    debate, _ = two_debates(conn)
    conn.execute(text("INSERT INTO debate_update_status (debate_id, run_id, status) VALUES (:d, :r, 'fetched')"),
                 {"d": debate, "r": run})
    assert status.mark_review(conn, [debate], "the parse check failed") == 1
    assert all(status.pending_debates(conn, stage) == [] for stage in status.STAGES[1:])


def test_the_speeches_of_a_pending_debate(conn):
    run = status.start_run(conn)
    debate, _ = two_debates(conn)
    conn.execute(text("INSERT INTO debate_update_status (debate_id, run_id, status) VALUES (:d, :r, 'named')"),
                 {"d": debate, "r": run})
    expected = list(conn.execute(text("SELECT id FROM speeches WHERE debate_id = :d ORDER BY id"), {"d": debate}).scalars())
    assert status.pending_speech_ids(conn, "summarised") == expected
    assert status.pending_speech_ids(conn, "tagged") == []


def test_each_paid_step_has_a_limit():
    for step in ("resolve_labels", "extract_entities", "embed_summaries", "judge_items", "link_entities",
                 "extract_bills", "judge_bills", "merge_bills", "judge_stances", "extract_arguments",
                 "group_arguments", "embed_arguments"):
        assert guard.limit(step) > 0
    with pytest.raises(KeyError):
        guard.limit("no_such_step")


def test_the_scale_and_the_option_change_the_limit(monkeypatch):
    base = guard.limit("judge_items")
    monkeypatch.setenv(guard.SCALE_VARIABLE, "3")
    assert guard.limit("judge_items") == base * 3
    assert guard.limit("judge_items", override=42) == 42


def test_an_estimate_above_the_limit_stops_before_any_call():
    calls = []

    def paid_step(estimate):
        guard.check("link_entities", estimate)
        calls.append(estimate)   # the model call

    paid_step(50 * 1_000)
    with pytest.raises(guard.OverLimit) as stop:
        paid_step(41_955 * 1_000)   # the run of 23 October 2026 that asked every old name again
    assert calls == [50_000]
    assert stop.value.code != 0 and "before any model call" in str(stop.value.code)


def test_an_empty_stage_selects_nothing_and_never_every_row(conn):
    """A bug that reads an empty list as "no filter" would ask the model about every stored row."""
    from torko.enrich.bills.extract_bills import all_debates
    from torko.identity.resolve_labels import pending_labels
    assert status.pending_debates(conn, "bills") == []
    assert all_debates(conn, None, []) == []
    assert all_debates(conn, None, None) != []   # no filter: every bill debate
    assert pending_labels(conn) == set()


def test_the_pending_labels_are_the_unnamed_labels_of_the_pending_debates(conn):
    from torko.identity.resolve_labels import pending_labels
    run = status.start_run(conn)
    debate = conn.execute(text("""SELECT t.debate_id FROM turns t WHERE t.person_id IS NULL AND t.role_id IS NULL
                                   AND t.speaker_label IS NOT NULL LIMIT 1""")).scalar()
    conn.execute(text("INSERT INTO debate_update_status (debate_id, run_id, status) VALUES (:d, :r, 'parsed')"),
                 {"d": debate, "r": run})
    expected = {(r.term, " ".join(r.label.split())) for r in conn.execute(text("""
        SELECT DISTINCT d.loksabha AS term, t.speaker_label AS label FROM turns t JOIN debates d ON d.id = t.debate_id
        WHERE d.id = :d AND t.person_id IS NULL AND t.role_id IS NULL AND t.speaker_label IS NOT NULL"""), {"d": debate})}
    assert expected and pending_labels(conn) == expected

from torko.web.pages import home
from tests.pages_db import page_conn  # noqa: F401


def test_shape_typical_keeps_old_keys_and_adds_named_counts():
    rows = [{"tag": "Jal Jeevan Mission", "type": "scheme", "n_ses": 20, "n_term": 40, "lift": 3.14159}]
    out = home.shape_typical(rows)
    assert out == [{"name": "Jal Jeevan Mission", "slug": "jal-jeevan-mission", "type": "scheme", "n": 20,
                    "speeches_in_session": 20, "n_term": 40, "speeches_in_term": 40, "lift": 3.1}]


def test_routes():
    (rule, fn), = home.ROUTES
    assert rule == "/home" and fn.prebuilt == "home"  # the route sends the prebuilt file


def test_home_page_on_database(page_conn):  # noqa: F811
    out = home.home_page(page_conn, {})
    assert out["typical"] and out["chamber"] and out["counts_note"]
    lifts = [t["lift"] for t in out["typical"]]
    assert lifts == sorted(lifts, reverse=True)
    assert all(t["speeches_in_session"] >= home.MIN_SPEECHES for t in out["typical"])
    assert set(out["lit"]) <= {t["slug"] for t in out["typical"]}
    # The newest session has the same name as on the debate pages, for example "Budget 2026".
    assert out["session_label"] and out["session_label"][-4:].isdigit()


def test_corpus_block_matches_direct_counts(page_conn):  # noqa: F811
    from sqlalchemy import text
    c = home.home_page(page_conn, {})["corpus"]
    q = lambda sql: page_conn.execute(text(sql)).scalar()  # noqa: E731
    assert c["debates"] == q("SELECT count(*) FROM debates")
    assert c["members"] == q("SELECT count(DISTINCT person_id) FROM speeches")
    assert c["tags"] == q("SELECT count(*) FROM tags WHERE status NOT IN ('rejected', 'merged')")
    assert c["terms"] == [r[0] for r in page_conn.execute(text("SELECT DISTINCT loksabha FROM debates ORDER BY 1"))]
    assert (c["first"], c["last"]) == (str(q("SELECT min(debate_date) FROM debates")), str(q("SELECT max(debate_date) FROM debates")))
    assert "No query computes it" in c["error_rate"]["source"]


def test_home_answer_adds_featured_and_the_method_figures(page_conn):  # noqa: F811
    d = home.home_answer(page_conn)
    assert {"corpus", "typical", "chamber", "lit"} <= set(d)
    assert {"member", "quote", "trend", "search_ideas"} <= set(d["featured"])
    assert {"total", "member", "chair_or_crowd"} <= set(d["method"]["turns"])
    assert {"total", "eligible", "with_tag", "min_words"} <= set(d["method"]["speeches"])

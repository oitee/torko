"""The site user torko_web can answer each API route, and it cannot read the pipeline or change the site tables.

The site logs in as torko_web (db/init/15-schemas.sql). That user reads the schemas app and live only. So a page query
that reads a pipeline table fails here. These tests read the local database. They are skipped when
TORKO_WEB_PASSWORD is not set, or when no database answers.
"""
import os

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

SKIP_RULES = ("/api/docs", "/api/openapi.json")


def site_url():
    password = os.environ.get("TORKO_WEB_PASSWORD")
    if not password:
        pytest.skip("TORKO_WEB_PASSWORD is not set")
    host = os.environ.get("POSTGRES_HOST", "localhost")
    port = os.environ.get("POSTGRES_PORT", "5432")
    name = os.environ.get("POSTGRES_DB", "torko")
    return f"postgresql+psycopg://torko_web:{password}@{host}:{port}/{name}"


@pytest.fixture
def site_engine():
    eng = create_engine(site_url(), future=True)
    try:
        eng.connect().close()
    except Exception as exc:  # no database, or no site user
        pytest.skip(f"no site user: {exc!s:.80}")
    yield eng
    eng.dispose()


@pytest.fixture
def client(site_engine, monkeypatch):
    """The Flask app with each connection made as torko_web, and with empty caches."""
    from torko.web import pages_api
    from torko.web import server
    from torko.web.pages import common
    monkeypatch.setenv("DATABASE_URL", str(site_engine.url.render_as_string(hide_password=False)))
    monkeypatch.setattr(pages_api, "_engine", None)
    monkeypatch.setattr(common, "_cache", {})
    monkeypatch.setattr(server, "_search_index", None)
    return server.app.test_client()


def test_the_site_user_cannot_read_the_pipeline(site_engine):
    with site_engine.connect() as conn:
        with pytest.raises(DBAPIError, match="permission denied"):
            conn.execute(text("SELECT 1 FROM pipeline.speech_items LIMIT 1"))


def test_the_site_user_reads_the_views_of_the_pipeline_tables(site_engine):
    with site_engine.connect() as conn:
        for view in ("speech_item_list", "entity_name_list", "speech_summaries"):
            assert conn.execute(text(f"SELECT count(*) FROM (SELECT 1 FROM {view} LIMIT 5) x")).scalar() == 5


def test_the_site_user_cannot_change_a_site_table(site_engine):
    with site_engine.connect() as conn:
        with pytest.raises(DBAPIError, match="permission denied"):
            conn.execute(text("UPDATE tags SET tag = tag WHERE false"))


def sample_keys(client):
    """One real key for each address argument. Some keys come from the API itself, as the site reads them."""
    from torko.db.engine import get_engine
    from torko.web.pages.common import slug
    with get_engine().connect() as conn:
        member = conn.execute(text("""SELECT person_id FROM app.speeches WHERE person_id IS NOT NULL
            GROUP BY 1 ORDER BY count(*) DESC LIMIT 1""")).scalar()
        speech, debate = conn.execute(text("""SELECT s.id, s.debate_id FROM app.speeches s
            WHERE EXISTS (SELECT 1 FROM app.speech_item_list i WHERE i.speech_id = s.id)
            ORDER BY s.id LIMIT 1""")).one()
        tag = conn.execute(text("""SELECT t.tag FROM app.subjects s JOIN app.tags t ON t.id = s.parent_tag_id
            ORDER BY s.n_speeches DESC LIMIT 1""")).scalar()
        bill = conn.execute(text("""SELECT b.id FROM app.bills b JOIN app.debate_bills db ON db.bill_id = b.id
            WHERE b.merged_into IS NULL GROUP BY b.id ORDER BY count(*) DESC LIMIT 1""")).scalar()
    parties = client.get("/api/parties").get_json()
    places = client.get("/api/places").get_json()
    party = next(p["code"] for p in (parties["parties"] if isinstance(parties, dict) else parties))
    place = next(p["slug"] for p in walk(places) if isinstance(p, dict) and p.get("page") and "slug" in p)
    return {"member_id": member, "speech_id": speech, "debate_id": debate, "slug": slug(tag), "bill_id": bill,
            "code": party, "place": place}


def walk(value):
    """Each dict inside a JSON answer, at any depth."""
    if isinstance(value, dict):
        yield value
        for v in value.values():
            yield from walk(v)
    elif isinstance(value, list):
        for v in value:
            yield from walk(v)


def test_each_api_route_answers_as_the_site_user(client):
    from torko.web import server
    k = sample_keys(client)
    calls = {
        "/api/bill/<int:bill_id>": f"/api/bill/{k['bill_id']}",
        "/api/bills": "/api/bills",
        "/api/compare": f"/api/compare?kind=party&a={k['code']}&b={k['code']}",
        "/api/debate/<int:debate_id>": f"/api/debate/{k['debate_id']}",
        "/api/home": "/api/home",
        "/api/home/featured": "/api/home/featured",
        "/api/member/<int:member_id>": f"/api/member/{k['member_id']}",
        "/api/method": "/api/method",
        "/api/my-mp": "/api/my-mp?q=a",
        "/api/parties": "/api/parties",
        "/api/party/<code>": f"/api/party/{k['code']}",
        "/api/place/<slug>": f"/api/place/{k['place']}",
        "/api/places": "/api/places",
        "/api/search": "/api/search?q=farmers",
        "/api/speech/<int:speech_id>": f"/api/speech/{k['speech_id']}",
        "/api/speeches": f"/api/speeches?q=water&sort=best&facets=1&member={k['member_id']}",
        "/api/tag/<slug>": f"/api/tag/{k['slug']}",
        "/api/today": "/api/today",
        "/api/trends": "/api/trends",
        "/api/trends/<slug>": f"/api/trends/{k['slug']}",
        "/api/trends/race": "/api/trends/race",
    }
    rules = {r.rule for r in server.app.url_map.iter_rules()
             if r.rule.startswith("/api/") and not r.rule.startswith(SKIP_RULES)}
    assert rules == set(calls), "a new API route needs a call in this test"
    failed = {}
    for rule, path in calls.items():
        resp = client.get(path)
        if resp.status_code != 200:
            failed[path] = resp.status_code
    assert failed == {}


def test_the_method_example_leaves_out_the_dropped_subjects_for_the_site_user(site_engine, caplog):
    """The site builds the Method page only when its file is absent. It cannot read the dropped subjects then."""
    from torko.db.engine import get_engine
    from torko.web.pages.method import subjects_example
    with get_engine().connect() as conn:
        full = subjects_example(conn)
    assert full["dropped_included"] is True
    assert any(not i["kept"] for i in full["items"])
    with site_engine.connect() as conn:
        with caplog.at_level("WARNING", logger="torko.web.pages.method"):
            site = subjects_example(conn)
    assert site["dropped_included"] is False
    assert all(i["kept"] for i in site["items"])
    assert [i["name"] for i in site["items"]] == [i["name"] for i in full["items"] if i["kept"]]
    assert "leaves out the dropped subjects" in caplog.text

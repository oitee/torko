"""The prebuilt answers are read as the site user, so they follow the rule that hides unpublished sittings."""
from torko.db import engine


def test_no_site_password_gives_no_site_address(monkeypatch):
    monkeypatch.delenv("TORKO_WEB_PASSWORD", raising=False)
    assert engine.site_database_url() is None


def test_the_site_address_logs_in_as_torko_web(monkeypatch):
    monkeypatch.setenv("TORKO_WEB_PASSWORD", "pw")
    monkeypatch.setenv("POSTGRES_HOST", "db")
    monkeypatch.setenv("POSTGRES_PORT", "6543")
    monkeypatch.setenv("POSTGRES_DB", "torko")
    assert engine.site_database_url() == "postgresql+psycopg://torko_web:pw@db:6543/torko"



def test_the_home_answers_use_the_site_connection_and_the_method_the_owner(monkeypatch):
    from torko.web import build_snapshots
    from torko.web.pages import prebuilt
    used = {}
    monkeypatch.setattr(prebuilt, "build", lambda conn, name, built_dir=None: used.setdefault(name, conn) and b"x")
    build_snapshots.build_all("owner", ["home", "home_featured", "method"], site_conn="site")
    assert used == {"home": "site", "home_featured": "site", "method": "owner"}


def test_with_no_site_connection_every_answer_uses_the_owner(monkeypatch):
    from torko.web import build_snapshots
    from torko.web.pages import prebuilt
    used = {}
    monkeypatch.setattr(prebuilt, "build", lambda conn, name, built_dir=None: used.setdefault(name, conn) and b"x")
    build_snapshots.build_all("owner", ["home", "method"])
    assert used == {"home": "owner", "method": "owner"}

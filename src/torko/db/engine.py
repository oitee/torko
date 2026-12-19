from __future__ import annotations

import os

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine


def database_url() -> str:
    if url := os.environ.get("DATABASE_URL"):
        return url
    user = os.environ.get("POSTGRES_USER", "postgres")
    password = os.environ.get("POSTGRES_PASSWORD", "")
    host = os.environ.get("POSTGRES_HOST", "localhost")
    port = os.environ.get("POSTGRES_PORT", "5432")
    name = os.environ.get("POSTGRES_DB", "torko")
    credentials = f"{user}:{password}" if password else user
    return f"postgresql+psycopg://{credentials}@{host}:{port}/{name}"


def get_engine() -> Engine:
    return create_engine(database_url(), future=True)


def site_database_url() -> str | None:
    """The address for the site user torko_web, or None when TORKO_WEB_PASSWORD is not set.

    The rule that hides the debates of an unpublished sitting applies to torko_web only, not to the owner of the
    tables. A step that writes an answer for the site (build_snapshots) reads with this user, so the answer never
    shows a hidden debate.
    """
    password = os.environ.get("TORKO_WEB_PASSWORD")
    if not password:
        return None
    host = os.environ.get("POSTGRES_HOST", "localhost")
    port = os.environ.get("POSTGRES_PORT", "5432")
    name = os.environ.get("POSTGRES_DB", "torko")
    return f"postgresql+psycopg://torko_web:{password}@{host}:{port}/{name}"


"""Each table and view says what it is, in a comment that starts with its kind (db/init/15-schemas.sql).

A built table names the script or the file that builds it, and that file must exist. No table stays in public.
These tests read the local database, and they are skipped when no database answers.
"""
import re
from pathlib import Path

import pytest
from sqlalchemy import text

ROOT = Path(__file__).resolve().parent.parent
KINDS = ("source", "answer", "built", "site state", "job state", "view")
SCHEMAS = ("pipeline", "app", "live")


@pytest.fixture(scope="module")
def relations():
    from torko.db.engine import get_engine
    try:
        conn = get_engine().connect()
    except Exception as exc:  # no database on this machine
        pytest.skip(f"no database: {exc!s:.80}")
    with conn:
        return conn.execute(text("""
            SELECT n.nspname, c.relname, obj_description(c.oid, 'pg_class')
            FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE c.relkind IN ('r', 'v', 'm') AND n.nspname IN ('public', 'pipeline', 'app', 'live')""")).all()


def kind_of(comment):
    m = re.match(r"kind: ([a-z ]+)\.", comment or "")
    return m.group(1) if m and m.group(1) in KINDS else None


def test_kind_reads_the_start_of_the_comment():
    assert kind_of("kind: site state. The vectors.") == "site state"
    assert kind_of("kind: copy. A table.") is None
    assert kind_of("A table with no kind.") is None
    assert kind_of(None) is None


def test_no_table_stays_in_public(relations):
    assert [r[1] for r in relations if r[0] == "public"] == []


def test_each_table_and_view_has_a_kind(relations):
    bad = [f"{s}.{n}" for s, n, c in relations if s in SCHEMAS and kind_of(c) is None]
    assert bad == []


def test_a_built_table_names_a_file_that_exists(relations):
    bad = []
    for s, n, c in relations:
        if kind_of(c) != "built":
            continue
        files = re.findall(r"[\w/]+\.(?:py|sql)", c)
        if not re.search(r"\b(Step|Rows): ", c) or not files or not all((ROOT / f).is_file() for f in files):
            bad.append(f"{s}.{n}")
    assert bad == []

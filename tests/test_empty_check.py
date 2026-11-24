"""`make rebuild-empty-db` must refuse a database with speeches (src/torko/db/empty_check.py)."""
import pytest
from sqlalchemy import text


def test_the_rebuild_stops_on_a_database_with_speeches():
    from torko.db.engine import get_engine
    from torko.db.empty_check import main
    try:
        with get_engine().connect() as conn:
            n = conn.execute(text("SELECT count(*) FROM speeches")).scalar()
    except Exception as exc:  # no database on this machine
        pytest.skip(f"no database: {exc!s:.80}")
    if not n:
        pytest.skip("the database holds no speech")
    with pytest.raises(SystemExit) as stop:
        main()
    assert "STOP" in str(stop.value.code)

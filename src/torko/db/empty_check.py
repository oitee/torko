"""Stop when the database already holds speeches. `make rebuild-empty-db` runs this check first.

Why. populate_turns and populate_speeches build the turns and the speeches of every debate again. On a database
with data, a rebuild gives new speech ids, and every summary, tag, and stance of the old speeches loses its speech.
So these steps run on all debates only when the database holds no speech.
"""
from sqlalchemy import text

from torko.db.engine import get_engine


def main() -> None:
    with get_engine().connect() as conn:
        n = conn.execute(text("SELECT count(*) FROM speeches")).scalar()
    if n:
        raise SystemExit(f"STOP: the database holds {n:,} speeches. A full rebuild would give them new ids, and every "
                         "summary, tag, and stance would lose its speech. Use `make daily` for new debates.")
    print("the database holds no speech: the rebuild can start", flush=True)


if __name__ == "__main__":
    main()

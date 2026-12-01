"""Move the provisional sittings whose paid stages are done to the review, or to the site.

    python -m torko.ingest.pdf.promote

The daily job runs this step after the stage `stances` and before the stage `published`. A sitting in the state
processing is done when each of its debates reached the stage `stances` or `published` in the daily job. Then:
    - with TORKO_PDF_REVIEW=on, the sitting goes to awaiting_review, and the site does not show it yet
    - with TORKO_PDF_REVIEW=off, the sitting is published (publish below)

publish: the sitting goes to published, and the same transaction retires every older version of the same day that
still has debates. So the site never shows two versions of one day, and never has a gap.
"""
from __future__ import annotations

from sqlalchemy import text

from torko.db.engine import get_engine
from torko.ingest.pdf import config, retire

DONE = ("stances", "published")


def done_sittings(conn) -> list[int]:
    """The sittings in processing whose debates all reached the stage `stances` or later."""
    return list(conn.execute(text("""
        SELECT s.id FROM sittings s
        WHERE s.state = 'processing'
          AND NOT EXISTS (
              SELECT 1 FROM debates d LEFT JOIN debate_update_status u ON u.debate_id = d.id
              WHERE d.sitting_id = s.id AND (u.status IS NULL OR u.status <> ALL(:done)))
        ORDER BY s.id"""), {"done": list(DONE)}).scalars())


def older_versions(conn, sitting_id: int) -> list[int]:
    """The older versions of the same day that still have debates."""
    return list(conn.execute(text("""
        SELECT o.id FROM sittings o JOIN sittings s ON (o.term, o.session, o.sitting_date) = (s.term, s.session, s.sitting_date)
        WHERE s.id = :i AND o.version < s.version AND o.state IN ('processing', 'awaiting_review', 'published')
        ORDER BY o.id"""), {"i": sitting_id}).scalars())


def newer_version(conn, sitting_id: int) -> int | None:
    return conn.execute(text("""
        SELECT o.version FROM sittings o JOIN sittings s ON (o.term, o.session, o.sitting_date) = (s.term, s.session, s.sitting_date)
        WHERE s.id = :i AND o.version > s.version ORDER BY o.version DESC LIMIT 1"""), {"i": sitting_id}).scalar()


def publish(conn, sitting_id: int, note: str | None = None) -> dict[str, int]:
    """Publish a sitting and retire its older versions. Returns the counts of the retired rows."""
    retired = retire.retire(conn, older_versions(conn, sitting_id), "replaced", note="replaced by a newer version")
    conn.execute(text("UPDATE sittings SET state = 'published', note = coalesce(:n, note), state_at = now() WHERE id = :i"),
                 {"n": note, "i": sitting_id})
    return retired


def to_review(conn, sitting_id: int) -> None:
    conn.execute(text("UPDATE sittings SET state = 'awaiting_review', state_at = now() WHERE id = :i"), {"i": sitting_id})


def main() -> None:
    cfg = config.load()
    with get_engine().begin() as conn:
        done = done_sittings(conn)
        for sitting in done:
            if cfg.review:
                to_review(conn, sitting)
            else:
                publish(conn, sitting, note="published with review off")
    action = "to awaiting_review" if cfg.review else "to published"
    print(f"{len(done)} provisional sittings moved {action}", flush=True)


if __name__ == "__main__":
    main()

"""Build the prebuilt API answers again: /api/home, /api/home/featured, /api/method.

Each answer goes to var/built/<name>.json. The routes send these files with no database call.
Run it from the repo root after each data update, or after a change to the featured sample:

    python -m torko.web.build_snapshots                      # all answers
    python -m torko.web.build_snapshots --only home method   # some answers
    python -m torko.web.build_snapshots --featured other.json

--featured builds the featured parts from another sample file. The default is data/home/featured.json.
src/torko/web/build_tag_related.py runs this script at its end, so the publish step runs it too.
After this script, clear the nginx cache of these addresses, or nginx keeps the old answers.

The home answers (SITE_USER_ANSWERS) are read as the site user torko_web when TORKO_WEB_PASSWORD is set
(engine.site_engine). Then they never show a debate of a sitting that waits for its review. Example: on 17 December 2026
the owner built /api/home, and its "last" date was 3 December, a sitting that the site must hide. The method answer
stays with the owner, because it reads the dropped subjects in the pipeline schema, which torko_web cannot read.
"""
import argparse
import time
from pathlib import Path


from sqlalchemy import create_engine  # noqa: E402

from torko.db.engine import get_engine, site_database_url  # noqa: E402
from torko.web.pages import home_featured, prebuilt  # noqa: E402


SITE_USER_ANSWERS = ("home", "home_featured")


def build_all(conn, names=None, featured=None, built_dir=None, site_conn=None):
    """Build each named answer, or all answers. Return name -> number of bytes.

    site_conn: a connection as the site user. The answers in SITE_USER_ANSWERS use it when it is given.
    """
    if featured:
        home_featured.FEATURED_FILE = featured
    out = {}
    for name in names or prebuilt.builders():
        use = site_conn if site_conn is not None and name in SITE_USER_ANSWERS else conn
        out[name] = len(prebuilt.build(use, name, built_dir))
    return out


def build_with_site_user(names=None, featured=None, built_dir=None):
    """Build the answers: the home answers as the site user when TORKO_WEB_PASSWORD is set, the rest as the owner."""
    url = site_database_url()
    with get_engine().connect() as conn:
        if url is None:
            return build_all(conn, names, featured, built_dir)
        site = create_engine(url, future=True)
        try:
            with site.connect() as site_conn:
                return build_all(conn, names, featured, built_dir, site_conn=site_conn)
        finally:
            site.dispose()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--only", nargs="+", choices=sorted(prebuilt.builders()), help="build only these answers")
    ap.add_argument("--featured", help="the featured sample file, in place of data/home/featured.json")
    args = ap.parse_args(argv)
    start = time.monotonic()
    sizes = build_with_site_user(args.only, args.featured)
    for name, n in sizes.items():
        print(f"{prebuilt.path_of(name)}: {n} bytes")
    print(f"built {len(sizes)} answers in {time.monotonic() - start:.1f} s")


if __name__ == "__main__":
    main()

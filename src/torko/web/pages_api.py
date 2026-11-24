"""The JSON routes of the public pages, as one Flask blueprint.

Each module in PAGES lives in the package pages/ and defines ROUTES: a list of (rule, function) pairs.
Each function takes a read-only connection and the route arguments, and returns a dict, or None when the
key is unknown (the route then answers 404). A module that does not exist yet is skipped.
"""
import importlib

from flask import Blueprint, Response, abort, jsonify, request

from torko.web.pages.common import engine

PAGES = ["home", "home_featured", "tag", "member", "place", "speech", "debate", "bill", "bills", "party", "parties", "places", "compare", "trends", "today", "my_mp", "speeches", "method"]

bp = Blueprint("pages", __name__, url_prefix="/api")
_engine = None


def get_engine():
    global _engine
    if _engine is None:
        _engine = engine()
    return _engine


def _view(fn):
    if getattr(fn, "prebuilt", None):  # a prebuilt answer is sent from its file, so it opens no connection
        def view(**kw):
            return fn(args=request.args)
        view.__name__ = f"{fn.page_module}.{fn.__name__}".replace(".", "_")
        view.page_module = fn.page_module
        return view

    def view(**kw):
        with get_engine().connect() as conn:
            out = fn(conn, **kw, args=request.args)
        if out is None:
            abort(404)
        if isinstance(out, Response):  # a page that sends a file, such as CSV, makes its own response
            return out
        return jsonify(out)
    view.__name__ = f"{fn.__module__}.{fn.__name__}".replace(".", "_")
    view.page_module = fn.__module__
    return view


def register(blueprint=bp, pages=PAGES):
    loaded = []
    for name in pages:
        try:
            mod = importlib.import_module(f"torko.web.pages.{name}")
        except ModuleNotFoundError as exc:
            if exc.name == f"torko.web.pages.{name}":
                continue
            raise
        for rule, fn in mod.ROUTES:
            blueprint.add_url_rule(rule, view_func=_view(fn))
        loaded.append(name)
    return loaded

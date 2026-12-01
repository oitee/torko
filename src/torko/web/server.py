from torko.paths import REPO
import os
import pathlib

from flask import Flask, Response, jsonify, request, send_from_directory

from torko.web import openapi
from torko.web import pages_api
from torko.web import robots
from torko.web import site_exists
from torko.web import site_head
from torko.web import sitemap
from torko.enrich.tags import tag_embed
from torko.enrich.tags import tag_search
from torko.web.pages import search_rank
from torko.db.engine import get_engine
from torko.web.pages.common import cached

app = Flask(__name__, static_folder=None)

pages_api.register()
app.register_blueprint(pages_api.bp)
# The API docs (/api/openapi.json, /api/docs/) exist only when API_DOCS=true. Never set it on the public server.
openapi.register(app)


_search_index = None


def search_index():
    """The tags, subjects, members and bills for /api/search. Read once per process: they change only when the pipeline runs."""
    global _search_index
    if _search_index is None:
        with get_engine().connect() as conn:
            _search_index = (*tag_search.load_index(conn), tag_search.load_members(conn), tag_search.load_bills(conn))
    return _search_index


@app.route("/api/search")
def api_search():
    """The bills, tags, places, subjects and members that match a search text.
    named lists the places and tags whose whole name is in the text, for the cards above the results.
    suggested lists up to 5 tags near the text in meaning, for the chips above the results."""
    q = request.args.get("q", "").strip()
    if not q:
        return jsonify({"error": "q is required"}), 400
    tags, subjects, members, bills = search_index()
    # The bills come first: a search for a bill name wants the bill page before the tag of the same name.
    results = tag_search.bill_matches(q, bills) + tag_search.search(q, tags, subjects, limit=20, members=members)
    for r in results:
        if r["kind"] in ("tag", "place"):
            r["subjects"] = [{"subject_id": s["subject_id"], "label": s["label"], "n_speeches": s["n_speeches"]}
                             for s in r["subjects"][:50]]
    named = tag_search.named_pages(q, tags)
    # The suggested tags need the vector of the search text. The speech search stores that vector, so a repeat
    # search makes no model call. When the model call fails, the answer has no suggestions and is not cached.
    vector = search_rank.query_vector(get_engine(), q)
    suggested = []
    if vector:
        with get_engine().connect() as conn:
            nearest = tag_search.nearest_tag_ids(conn, vector, tag_embed.MODEL)
        suggested = tag_search.suggested_tags(nearest, tags, skip={p["slug"] for p in named})
    resp = jsonify({"query": q, "results": results, "named": named, "suggested": suggested})
    if not vector:
        resp.headers["Cache-Control"] = "no-store"
    return resp


# The new public site: a single-page app that Vite builds into web/dist/.
# Flask sends the one file index.html for every page address, and the browser picks the page.
WEB_DIST = REPO / "web" / "dist"
SITE_PAGES = ["/", "/tag/<slug>", "/member/<int:member_id>", "/speech/<int:speech_id>", "/debate/<int:debate_id>", "/bill/<int:bill_id>", "/bills",
              "/place/<slug>", "/places", "/my-mp", "/party/<code>", "/parties", "/search", "/trends", "/method"]


def site_index(status=200):
    """index.html of the built site, with the given status. A 404 when the site is not built."""
    if not (WEB_DIST / "index.html").is_file():
        return "The site is not built. Run: cd web && npm run build", 404
    resp = send_from_directory(WEB_DIST, "index.html", max_age=0)
    resp.status_code = status
    return resp


def site_page(**kw):
    """The site, or the site with status 404 when the address names an item that does not exist.
    A speech page also gets its own title and description in the HTML, for link previews and search engines."""
    if "speech_id" in kw:
        with pages_api.get_engine().connect() as conn:
            head = site_head.speech_head(conn, kw["speech_id"])
        if head is None:
            return site_index(404)
        return site_index_with_head(head)
    if kw:
        with pages_api.get_engine().connect() as conn:
            if not site_exists.exists(conn, request.url_rule.rule, kw):
                return site_index(404)
            if "debate_id" in kw and site_head.debate_is_provisional(conn, kw["debate_id"]):
                return site_index_with_head({"noindex": True})
    return site_index()


def site_index_with_head(head):
    """index.html of the built site, with the title and the description of one page written into it."""
    index = WEB_DIST / "index.html"
    if not index.is_file():
        return "The site is not built. Run: cd web && npm run build", 404
    resp = Response(site_head.render(index.read_text(encoding="utf-8"), head), mimetype="text/html")
    resp.headers["Cache-Control"] = "no-cache"
    return resp


for rule in SITE_PAGES:
    app.add_url_rule(rule, endpoint="site_" + (rule.strip("/").split("/")[0] or "home"), view_func=site_page)


@app.route("/assets/<path:name>")
def site_assets(name):
    """The built JavaScript and CSS. Each file name holds a hash of its content, so a browser can keep it for a year."""
    return send_from_directory(WEB_DIST / "assets", name, max_age=365 * 24 * 3600)


# The site icons. Vite copies them from web/public/ to the root of web/dist/. A browser asks for /favicon.ico
# also when the page does not name it, so each file has its own address at the root.
SITE_ICONS = ["favicon.svg", "favicon.ico", "apple-touch-icon.png"]


def site_icon(name):
    """One site icon. A browser can keep it for one day."""
    return send_from_directory(WEB_DIST, name, max_age=24 * 3600)


for icon in SITE_ICONS:
    app.add_url_rule("/" + icon, endpoint="icon_" + icon.replace(".", "_").replace("-", "_"),
                     view_func=lambda icon=icon: site_icon(icon))


@app.route("/robots.txt")
def robots_txt():
    """Which crawlers may read which addresses. The policy is in robots.py."""
    return Response(robots.render(sitemap.site_url()), mimetype="text/plain")


@app.route("/sitemap.xml")
def site_map():
    """The page addresses that search engines may index. The list is built once an hour, because it reads every tag."""
    def build():
        with pages_api.get_engine().connect() as conn:
            return sitemap.render(sitemap.site_url(), sitemap.page_paths(conn))
    return Response(cached("sitemap_xml", build), mimetype="application/xml")


@app.errorhandler(404)
def not_found(error):
    """An address with no page gets the site with status 404, so that search engines do not store it.
    The site shows its own "Page not found". An API address keeps the plain 404."""
    if request.path.startswith("/api/") or not (WEB_DIST / "index.html").is_file():
        return error
    return site_index(404)


if __name__ == "__main__":
    # FLASK_DEBUG=false turns off the debug mode. The default is true, for local work.
    app.run(debug=os.environ.get("FLASK_DEBUG", "true").lower() == "true", port=5050)

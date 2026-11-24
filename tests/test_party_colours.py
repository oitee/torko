import pytest

from torko.identity import party_history as ph
from torko.identity.build_party_colours import legend_colours, pick_colours
from torko.identity.load_party_history import read_party_colours

LEGEND = ('<span class="legend-color" style="border:1px solid black;background-color:#00bfff">&#160;</span>&#160;'
          '<a href="/wiki/Jammu_%26_Kashmir_National_Conference" title="x">JKNC</a>'
          '<span class="legend-color" style="background-color:#FF9933">&#160;</span>'
          '<a href="/wiki/BJP" title="BJP">BJP</a>')


def test_legend_colours_reads_the_article_and_follows_redirects():
    out = legend_colours(LEGEND, {"BJP": "Bharatiya Janata Party"})
    assert out == [("Jammu & Kashmir National Conference", "#00BFFF"), ("Bharatiya Janata Party", "#FF9933")]


def test_pick_colours_takes_the_latest_term_and_drops_rows_with_no_code():
    found = [(18, "Trinamool", "#13D6B6"), (14, "Trinamool", "#20C646"), (18, "Others", "#DDDDBB")]
    assert pick_colours(found, {"Trinamool": "AITC"}) == {"AITC": ("#13D6B6", "Trinamool", 18)}


def test_read_party_colours_refuses_a_bad_colour():
    assert read_party_colours([{"code": "INC", "colour": "#00bfff"}]) == {"INC": "#00BFFF"}
    with pytest.raises(SystemExit):
        read_party_colours([{"code": "INC", "colour": "#00bfff"}, {"code": "BJP", "colour": "orange"}])


def test_the_table_reads_and_has_one_row_per_code():
    from torko.db.engine import get_engine
    try:
        conn = get_engine().connect()
    except Exception as exc:  # no database on this machine
        pytest.skip(f"no database: {exc!s:.80}")
    with conn:
        rows = ph.read_source(conn, "party_colours", "code, colour")
    colours = read_party_colours(rows)
    codes = [r["code"] for r in rows]
    assert len(codes) == len(set(codes)) == len(colours)
    assert colours["INC"] == "#00BFFF" and colours["BJP"] == "#FF9933"

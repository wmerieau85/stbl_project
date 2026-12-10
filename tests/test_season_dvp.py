"""Défense contre chaque poste (FantasyPros) : lecture du JSON de la page, onglet dvp."""
import os

import pytest

from scripts.season import dvp

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "fantasypros_dvp_sg.html")


def _html():
    return open(FIXTURE, encoding="utf-8").read()


def test_parse_reads_the_report_json():
    rows = {r["team"]: r for r in dvp.parse(_html())}
    assert set(rows) == {"ATL", "CHI", "MIA"}
    chi = rows["CHI"]
    assert chi["name"] == "Chicago Bulls"
    assert (chi["pts"], chi["reb"], chi["stl"], chi["tov"], chi["fgp"], chi["ftp"]) == (26.24, 7.18, 2.27, 2.35, 49.2, 78.51)


@pytest.mark.parametrize("html", ["", "<html>pas de données</html>",
                                  "<script>window.FP.reportConfig = {\"table\": {\"rows\": []}};</script>"])
def test_parse_explains_missing_data(html):
    with pytest.raises(dvp.DvpError):
        dvp.parse(html)


class _Http:
    def __init__(self, pages):
        self.pages, self.urls = pages, []

    def get_text(self, url):
        self.urls.append(url)
        return self.pages.get(url.split("position=")[1].split("&")[0])


def test_fetch_every_position_and_skip_failures():
    http = _Http({"PG": _html(), "SG": _html(), "SF": None, "PF": "<html></html>", "C": _html()})
    data = dvp.fetch("2026-27", http)
    assert set(data) == {"PG", "SG", "C"}
    assert http.urls[1] == "https://www.fantasypros.com/nba/defense-vs-position.php?position=SG&year=2026"


def test_rows_layout_with_league_average():
    from datetime import date

    out = dvp.rows({"SG": dvp.parse(_html())}, today=date(2026, 12, 10))
    assert out[0] == dvp.HEADER
    avg = out[1]
    assert avg[:3] == ["SG", "", dvp.AVERAGE] and avg[-1] == "2026-12-10"
    assert avg[3] == round((22.34 + 26.24 + 25.52) / 3, 2)
    assert [r[1] for r in out[2:]] == ["ATL", "CHI", "MIA"] and len(out[2]) == len(dvp.HEADER)

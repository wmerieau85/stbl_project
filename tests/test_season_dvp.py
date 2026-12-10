"""Défense contre chaque poste (FantasyPros) : lecture du JSON de la page, onglet dvp."""
import json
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


TEAMS = ["T%02d" % i for i in range(30)]


def _page(n=30, logged=True):
    rows = [{"id": t, "team": {"id": t, "name": t}, "points": 20.0 + i} for i, t in enumerate(TEAMS[:n])]
    nav = '{"userLevel":"basic","isLoggedIn":%s}' % ("true" if logged else "false")
    return ("<script>FP.navigationSettings = %s;</script><script>window.FP.reportConfig = %s;</script>"
            % (nav, json.dumps({"table": {"rows": rows}})))


LOGIN_PAGE = """<form id="search" action="/search"><input type="text" name="q"></form>
<form method="post" action="/accounts/login/?next=/">
  <input type="hidden" name="csrfmiddlewaretoken" value="tok">
  <input type="email" name="username"><input type="password" name="password">
</form>"""


class _Http:
    """Faux client : pages par poste selon l'accès (cookie ou session connectée)."""

    def __init__(self, pages, login_ok=True, cookie_ok=True):
        self.pages, self.login_ok, self.cookie_ok = pages, login_ok, cookie_ok
        self.urls, self.posts, self.connected = [], [], False

    def get_text(self, url, headers=None):
        self.urls.append((url, headers))
        if url == dvp.LOGIN_URL:
            return LOGIN_PAGE
        position = url.split("position=")[1].split("&")[0]
        full = self.connected or (headers is not None and self.cookie_ok)
        page = self.pages.get(position, "full")
        return {"full": _page(30) if full else _page(5, logged=False)}.get(page, page)

    def post_text(self, url, data, headers=None):
        self.posts.append((url, data))
        self.connected = self.login_ok
        return _page(0, logged=self.login_ok).replace("window.FP.reportConfig", "x")


CREDS = {dvp.ENV_USER: "moi@exemple.fr", dvp.ENV_PASSWORD: "secret", dvp.ENV_COOKIE: "sessionid=abc; csrftoken=x"}


def test_login_form_finds_password_form():
    form = dvp.login_form(LOGIN_PAGE)
    assert form["action"] == "https://secure.fantasypros.com/accounts/login/?next=/"
    assert (form["user"], form["password"], form["hidden"]) == ("username", "password", {"csrfmiddlewaretoken": "tok"})
    assert dvp.login_form("<form><input name=q></form>") is None


def test_fetch_logs_in_with_credentials():
    http = _Http({"SF": None})
    data = dvp.fetch("2026-27", http, credentials=CREDS)
    assert set(data) == {"PG", "SG", "PF", "C"} and len(data["PG"]) == 30
    assert http.posts == [("https://secure.fantasypros.com/accounts/login/?next=/",
                           {"csrfmiddlewaretoken": "tok", "username": "moi@exemple.fr", "password": "secret"})]
    assert http.urls[1] == ("https://www.fantasypros.com/nba/defense-vs-position.php?position=PG&year=2026", None)


def test_fetch_falls_back_to_cookie_when_login_refused(caplog):
    http = _Http({}, login_ok=False)
    data = dvp.fetch("2026-27", http, credentials=CREDS)
    assert len(data) == 5
    assert http.urls[-1][1] == {"Cookie": "sessionid=abc; csrftoken=x"}
    assert "Connexion FantasyPros refusée" in caplog.text


def test_fetch_rejects_partial_tables(caplog):
    http = _Http({}, cookie_ok=False)
    assert dvp.fetch("2026-27", http, credentials={dvp.ENV_COOKIE: "Cookie: sessionid=abc"}) == {}
    assert "5 équipes seulement (non connecté)" in caplog.text and "Cookie FantasyPros expiré" in caplog.text
    assert dvp.fetch("2026-27", _Http({}), credentials={}) == {}
    assert "Aucun accès FantasyPros configuré" in caplog.text


@pytest.mark.parametrize("value, expected", [("Cookie: a=1; b=2", "a=1; b=2"), (" a=1 ", "a=1"), ("abc", None)])
def test_cookie_header(value, expected):
    assert dvp.cookie_header(value) == expected


def test_update_keeps_tab_when_a_position_is_missing(monkeypatch):
    written = []
    monkeypatch.setattr("scripts.sheets.write_tab", lambda book, tab, rows: written.append((tab, rows)))
    settings = {"active_season": "2026-27"}
    monkeypatch.setattr(dvp, "fetch", lambda season, http: {p: [] for p in dvp.POSITIONS[:4]})
    assert dvp.update(None, {}, settings) == 0 and written == []
    full = {p: [{"team": t, "name": t, **{n: 1.0 for _, n, _ in dvp.FIELDS}} for t in TEAMS] for p in dvp.POSITIONS}
    monkeypatch.setattr(dvp, "fetch", lambda season, http: full)
    assert dvp.update(None, {"google_sheets": {"dvp_tab": "dvp"}}, settings) == 5
    assert written[0][0] == "dvp" and len(written[0][1]) == 1 + 5 * 31


def test_rows_layout_with_league_average():
    from datetime import date

    out = dvp.rows({"SG": dvp.parse(_html())}, today=date(2026, 12, 10))
    assert out[0] == dvp.HEADER
    avg = out[1]
    assert avg[:3] == ["SG", "", dvp.AVERAGE] and avg[-1] == "2026-12-10"
    assert avg[3] == round((22.34 + 26.24 + 25.52) / 3, 2)
    assert [r[1] for r in out[2:]] == ["ATL", "CHI", "MIA"] and len(out[2]) == len(dvp.HEADER)

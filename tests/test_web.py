"""Page web de board (scripts.web) : lue depuis les lignes que les modules écrivent réellement."""

import base64
import json
import os
import re
from datetime import date, datetime

import numpy as np
import pytest

from scripts import cloud, web
from scripts.draft.pool import STATS, Player, Pool
from scripts.draft.projections_tab import HEADER as BDD_HEADER
from scripts.season import moves, report, tonight
from scripts.season.engine import project_team, standings_projection

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TODAY = date(2026, 10, 31)
GAMES = [(f"2026-11-{d:02d}", "DEN", "LAL") for d in range(1, 11)]
VALUES = {"A": 5, "B": 2, "C": 9, "D": 3, "E": 6, "F": 5}


def _result(league):
    players = []
    for i, (name, value) in enumerate(VALUES.items()):
        per_game = np.zeros(len(STATS))
        per_game[STATS.index("pts")] = value
        players.append(Player(idx=i, player_id=i, name=name, team="DEN", positions="C", gp=10, per_game=per_game,
                              value_avg=float(value), value_tot=float(value), rank_tot=i, adp=None, market=i))
    pool = Pool(players)
    teams = [project_team(m, m, {"players": [{"player": n, "nba_team": "DEN", "positions": "C", "slot": "C"}
                                             for n in names], "games": {"C": {"remaining": 20}}},
                          None, pool, None, GAMES, TODAY, 15, league)
             for m, names in {"Moi": ["A", "B"], "Rival": ["C", "D"], "Autre": ["E", "F"]}.items()]
    return {"teams": teams, "categories": ["pts"], "weights": [1.0], "today": TODAY, "my_team": "Moi",
            "projection": standings_projection(teams, ["pts"], [1.0], sims=50),
            "context": {"lt_pool": pool, "st_pool": None, "games": GAMES, "today": TODAY, "horizon": 15,
                        "league": league}}


@pytest.fixture
def league():
    return {"games": {"per_slot": 82}, "roster": {"C": 2}, "draft": {"my_team": "Moi"}, "season": {"simulations": 50},
            "moves": {"value_tolerance": 1.0, "max_results": 20, "min_results": 0, "min_gain": 0,
                      "players": [{"manager": "Moi", "player": "B"}],
                      "compare": {"type": "manager", "manager": "Rival"}}}


def _tonight():
    def line(name, gain, verdict):
        row = [""] * len(tonight.HEADER)
        for key, value in {"Joueur": name, "Match": "@ LAL", "Heure (Paris)": "02:00", "PTS": 12.5, "3PM": 2.5, "FG%": 44.0,
                           "Gain du match (pts roto)": gain, "Verdict": verdict}.items():
            row[tonight.HEADER.index(key)] = value
        return row
    out = [["Ce soir (Moi) : matchs du 2026-10-31 (date de New York)", "aide"], tonight.HEADER,
           line("A", 0.04, "Jouer"), line("B", -0.1, "Garder le match"), ["Sans match : - ; blessés : -"]]
    return out + [[] for _ in range(tonight.BLOCK_ROWS - len(out))]


def test_season_blocks_come_from_season_reco(league):
    rows = report.season_rows(_result(league), league, _tonight())
    data = web.season(rows)
    assert data["me"] == "Moi" and data["date"] == "2026-10-31"
    assert [s["manager"] for s in data["standings"]] == ["Rival", "Autre", "Moi"]
    mine = next(s for s in data["standings"] if s["manager"] == "Moi")
    assert [c["cat"] for c in data["categories"]] == ["PTS"]
    assert data["categories"][0]["points"] == pytest.approx(mine["points"], abs=0.1)
    assert [p["name"] for p in data["roster"]] == ["A", "B"]
    assert all(isinstance(p[k], int) for p in data["roster"] for k in ("lt", "st")) and data["roster"][0]["st"] > 0
    assert data["teams"] == {"Moi": ["A", "B"], "Rival": ["C", "D"], "Autre": ["E", "F"]}
    evening = web.tonight(rows)
    assert [(p["name"], p["verdict"], p["gain"]) for p in evening["players"]] == [
        ("A", "Jouer", 0.04), ("B", "Garder le match", -0.1)]
    assert dict(zip(web.CATS, evening["players"][0]["stats"])) == {
        **dict.fromkeys(web.CATS), "FG%": 0.44, "3P": 2.5, "PTS": 12.5}
    assert evening["info"].startswith("Sans match") and evening["title"].startswith("matchs du 2026-10-31")


def test_tonight_message_when_not_computed():
    assert web.tonight(tonight.placeholder("bloc non calculé"))["info"] == "bloc non calculé"
    rows = [["Ce soir (Moi) : matchs du 2026-10-31", "aide"], ["Programme du soir indisponible (ESPN)."], []]
    assert web.tonight(rows) == {"title": "matchs du 2026-10-31", "players": [],
                                 "info": "Programme du soir indisponible (ESPN)."}


def test_moves_come_from_the_search_not_the_simulation(league):
    out = moves.simulate(_result(league), league)
    rows = moves.rows(out)
    rows = (rows + [[] for _ in range(moves.SIM_ROW)])[:moves.SIM_ROW - 1] + [["Simulation d'un mouvement"],
                                                                           moves._header(["PTS"]), [1, "X", "Y"]]
    data = web.moves(rows)
    assert [(m["give"], m["get"]) for m in data["moves"]] == [("B", "C"), ("B", "D")]
    assert data["moves"][0]["manager"] == "Rival" and data["moves"][0]["cats"][0][0] == "PTS"
    assert data["moves"][0]["mine"] == pytest.approx(out["moves"][0].my_gain, abs=0.01)
    assert data["date"] == "2026-10-31" and data["search"].startswith("échange avec Rival")


def test_simulation_shows_both_teams_and_is_empty_without_one(league):
    league["moves"]["simulate"] = {"team1": ["B"], "team2": ["C"]}
    out = moves.simulate_trade(_result(league), league)
    rows = [["Mouvements - simulation au 2026-10-31"]] + [[] for _ in range(moves.SIM_ROW - 2)]
    data = web.simulation(rows + moves.simulation_rows(out))
    assert [t[0] for t in data["teams"]] == ["Moi", "Rival"] and "->" in data["teams"][0][1]
    assert [(m["give"], m["get"], m["manager"]) for m in data["moves"]] == [("B", "C", "Rival")]
    assert data["search"].startswith("Moi cède B") and web.moves(rows)["moves"] == []
    out["counters"] = [out["move"]]
    out["move"].tier = "changed"
    data = web.simulation(rows + moves.simulation_rows(out))
    assert len(data["moves"]) == 1 and [(m["give"], m["status"]) for m in data["counters"]] == [("B", "offre modifiée")]
    out["counters"] = []
    data = web.simulation(rows + moves.simulation_rows(out))
    assert data["counters"] == [] and data["counter_message"].startswith("aucune contre-propale")
    empty = web.simulation(rows)
    assert empty["moves"] == [] and empty["teams"] == [] and empty["counters"] == [] and empty["counter_message"] == ""


def test_moves_message_when_nothing_found():
    rows = [["Mouvements - simulation au 2026-10-31"], [], moves._header(["PTS"]), ["", "aucun échange"], []]
    assert web.moves(rows)["moves"] == [] and web.moves(rows)["message"] == "aucun échange"
    assert web.moves([])["moves"] == []


def test_free_agents_without_team_sorted_by_rank_per_game():
    head = ["Team Draft", "Team Season", "Phase"] + BDD_HEADER
    rank, points = head.index("RANG"), head.index("PTS")

    def line(team, phase, name, r):
        row = [""] * len(head)
        row[1], row[2], row[3], row[points], row[rank] = team, phase, name, 10.0 + (r or 0), r
        return row
    rows = [head, line("", "lt", "Second", 40), line("Rival", "lt", "Pris", 1), line("", "lt", "Premier", 12),
            line("", "st", "Court", 3), line("", "lt", "Sans rang", "")]
    free = web.free_agents(rows, {})
    assert [p[0] for p in free["lt"]] == ["Premier", "Second"] and [p[0] for p in free["st"]] == ["Court"]
    assert free["lt"][0][1 + web.STATS.index("PTS")] == 22.0
    assert web.free_agents([], {}) == {"lt": [], "st": []}


def _bdd(*lines):
    """Lignes de bdd : (équipe, phase, joueur, {stat par match})."""
    head = ["Team Draft", "Team Season", "Phase"] + BDD_HEADER
    names = [h.strip() for h in head]
    rows = [head]
    for team, phase, name, stats in lines:
        row = [""] * len(head)
        row[1:4] = team, phase, name
        for key, value in stats.items():
            row[names.index(key)] = value
        rows.append(row)
    return rows


def test_nine_categories_are_weighted_by_games_like_board():
    stats = web.projections(_bdd(
        ("", "lt", "A", {"PTS": 20, "FG": 8, "FGA": 16, "TRB": 10}), ("", "st", "A", {"PTS": 10, "FG": 1, "FGA": 4}),
        ("", "lt", "B", {"PTS": 5, "FG": 2, "FGA": 2}), ("", "season", "A", {"PTS": 99})), {})
    line = dict(zip(web.CATS, web.weighted(stats, [("A", 30, 10)])))
    assert line["PTS"] == 17.5 and line["REB"] == 7.5
    assert line["FG%"] == pytest.approx((8 * 30 + 1 * 10) / (16 * 30 + 4 * 10)) and line["FT%"] is None
    assert web.weighted(stats, [("A", 0, 0)]) is None and web.weighted(stats, [("Inconnu", 5, 5)]) is None

    games = moves._games([("A", 40, 41, 10, 30), ("B", 40, 40, 0, 40), ("C", 0, 40, 0, 0)])
    move = {"games": games}
    web.add_stats({"season": {"roster": []}, "search": {"moves": [move]}, "sim": {"moves": []}}, stats)
    assert [(g["name"], g["lt"], g["st"]) for g in move["got"]] == [
        ("A", 30, 10), ("B", 40, 0), ("C", 0, 0), ("Ensemble", 70, 10)]
    assert move["got"][2]["stats"] is None
    assert move["got"][3]["stats"][-1] == pytest.approx((17.5 * 40 + 5 * 40) / 80)


def test_page_embeds_data_without_closing_the_script():
    html = web.page({"x": "</script><b>é"})
    assert html.count("</script>") == 1 and web.MARK not in html
    assert json.loads(re.search(r"let D=/\*DATA\*/(.*)/\*END\*/;\n", html).group(1)) == {"x": "</script><b>é"}


class Sheet:
    def __init__(self, title, rows=()):
        self.title, self.rows, self.hidden = title, [list(r) for r in rows], False
        self.row_count = self.col_count = 100

    def get_all_values(self, value_render_option=None):
        assert value_render_option == "UNFORMATTED_VALUE"
        return self.rows

    def clear(self):
        self.rows = []

    def update(self, values, range_name, value_input_option):
        assert (range_name, value_input_option) == ("A1", "RAW")
        self.rows = values

    def hide(self):
        self.hidden = True


class Book:
    def __init__(self, sheets=()):
        self.sheets = list(sheets)

    def worksheets(self):
        return self.sheets

    def worksheet(self, title):
        import gspread
        found = [s for s in self.sheets if s.title == title]
        if not found:
            raise gspread.WorksheetNotFound(title)
        return found[0]

    def add_worksheet(self, title, rows, cols):
        self.sheets.append(Sheet(title))
        return self.sheets[-1]


def test_web_tab_holds_the_whole_page_and_is_hidden_once():
    book, html = Book(), "é" * 50000
    web.push(book, html, "2026-10-31 10:00:00")
    tab = book.worksheet(web.WEB_TAB)
    (_, size), *parts = tab.rows
    text = "".join(r[0] for r in parts)
    assert len(parts) > 1 and all(len(r[0]) <= web.CHUNK for r in parts) and len(text) == size
    assert base64.b64decode(text).decode("utf-8") == html and tab.hidden
    tab.hidden = False
    web.push(book, "court", "2026-10-31 11:00:00")
    assert not tab.hidden and len(tab.rows) == 2


def test_page_is_built_even_when_every_tab_is_missing():
    data = web.build(Book(), {}, datetime(2026, 10, 31, 10, 5))
    assert data["updated"] == "31/10/2026 à 10:05" and data["season"]["standings"] == []
    assert web.page(data)


def test_failure_is_a_warning(monkeypatch):
    from scripts import sheets

    def refuse(*_):
        raise sheets.SheetsError("accès refusé")
    monkeypatch.setattr(sheets, "open_spreadsheet", refuse)
    assert web.main([]) == cloud.WARNING_RC


def test_apps_script_reads_the_same_tab():
    script = open(os.path.join(ROOT, "apps_script", "stbl_menu.gs"), encoding="utf-8").read()
    assert f"var WEB_TAB = '{web.WEB_TAB}'" in script and "function doGet()" in script
    page = open(web.TEMPLATE, encoding="utf-8").read()
    called = set(re.findall(r"(?:call|start)\('(\w+)'", page))
    assert called == {"webRefresh", "webSimulate", "webStatus", "webHtml"}
    assert all(f"function {name}(" in script for name in called)

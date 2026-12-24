"""Défense contre chaque poste : feuilles de match ESPN -> dvp_games -> onglet dvp."""
import json
from datetime import date

import pytest

from scripts.season import dvp

LABELS = ["MIN", "PTS", "FG", "3PT", "FT", "REB", "AST", "TO", "STL", "BLK", "OREB", "DREB", "PF", "+/-"]


def _athlete(name, pos, pts, fg, tp, ft, reb, ast, tov, stl, blk, dnp=False):
    stats = [] if dnp else ["30", str(pts), fg, tp, ft, str(reb), str(ast), str(tov), str(stl), str(blk), "0", "0", "1", "+1"]
    return {"athlete": {"displayName": name, "position": {"abbreviation": pos}}, "didNotPlay": dnp, "stats": stats}


def _summary(home="NO", away="GS", home_players=None, away_players=None):
    def block(team, players):
        return {"team": {"abbreviation": team}, "statistics": [{"labels": LABELS, "athletes": players}]}

    return {"header": {"competitions": [{"competitors": [{"homeAway": "home", "team": {"abbreviation": home}},
                                                         {"homeAway": "away", "team": {"abbreviation": away}}]}]},
            "boxscore": {"players": [block(away, away_players or []), block(home, home_players or [])]}}


GSW = [_athlete("Stephen Curry", "G", 47, "14-21", "9-12", "10-11", 2, 3, 2, 0, 0),
       _athlete("Brandin Podziemski", "SG", 10, "4-10", "2-5", "0-0", 5, 4, 1, 2, 0),
       _athlete("Draymond Green", "F", 5, "2-4", "0-0", "1-4", 10, 9, 4, 0, 0),
       _athlete("Remplaçant", "C", 0, "0-0", "0-0", "0-0", 0, 0, 0, 0, 0, dnp=True)]
NOP = [_athlete("Zion Williamson", "F", 29, "10-17", "2-4", "7-10", 9, 3, 3, 1, 1),
       _athlete("Yves Missi", "C", 2, "1-2", "0-0", "0-2", 5, 0, 0, 0, 0)]


def _row(rows, defense, pos):
    return next(r for r in rows if r[2] == defense and r[5] == pos)


def test_game_rows_sum_by_position_against_the_opponent():
    rows = dvp.game_rows("401", "2026-12-07", _summary(home_players=NOP, away_players=GSW))
    assert len(rows) == 6
    g = dict(zip(dvp.STATS, _row(rows, "NOP", "G")[6:]))
    assert _row(rows, "NOP", "G")[:6] == ["401", "2026-12-07", "NOP", "GSW", "Dom", "G"]
    assert (g["pts"], g["fgm"], g["fga"], g["fg3m"], g["ftm"], g["fta"], g["stl"]) == (57, 18, 31, 11, 10, 11, 2)
    assert _row(rows, "NOP", "C")[6:] == [0.0] * len(dvp.STATS)          # remplaçant sans minute : ignoré
    gsw_f = _row(rows, "GSW", "F")
    assert gsw_f[4] == "Ext" and gsw_f[6] == 29


def test_game_rows_rejects_incomplete_box_score():
    data = _summary(home_players=NOP, away_players=GSW)
    data["boxscore"]["players"].pop()
    with pytest.raises(ValueError):
        dvp.game_rows("401", "2026-12-07", data)


@pytest.mark.parametrize("code, expected", [("G", "G"), ("PG", "G"), ("SF", "F"), ("F-C", "F"), ("C", "C"), ("", None)])
def test_position(code, expected):
    assert dvp.position(code) == expected


def test_scoreboard_keeps_completed_regular_season_games():
    board = {"events": [{"id": 1, "season": {"type": 2}, "status": {"type": {"completed": True}}},
                        {"id": 2, "season": {"type": 2}, "status": {"type": {"completed": False}}},
                        {"id": 3, "season": {"type": 1}, "status": {"type": {"completed": True}}}]}
    assert dvp.scoreboard_events(board) == ["1"]


def test_days_to_read_skips_known_days_but_rechecks_the_last_ones():
    stored = [["1", "2026-10-21"], ["2", "2026-10-22"], ["3", "2026-10-23"], ["4", "2026-10-24"]]
    days = dvp.days_to_read(stored, date(2026, 10, 20), date(2026, 10, 26))
    assert days == ["2026-10-20", "2026-10-23", "2026-10-24", "2026-10-25", "2026-10-26"]


class _Http:
    def __init__(self, boards, summaries):
        self.boards, self.summaries, self.urls = boards, summaries, []

    def get_text(self, url):
        self.urls.append(url)
        if "scoreboard" in url:
            board = self.boards.get(url.rsplit("=", 1)[1])
            return json.dumps({"events": [{"id": e, "season": {"type": 2}, "status": {"type": {"completed": True}}}
                                          for e in board or []]})
        summary = self.summaries.get(url.rsplit("=", 1)[1])
        return None if summary is None else json.dumps(summary)


def test_fetch_reads_only_new_games_and_reports_failures(caplog):
    stored = dvp.game_rows("100", "2026-10-21", _summary(home_players=NOP, away_players=GSW))
    http = _Http({"20261021": ["100"], "20261022": ["200", "300"]},
                 {"200": _summary("BOS", "NY", NOP, GSW)})
    rows, added = dvp.fetch(stored, "2026-27", date(2026, 10, 22), http)
    assert added == 1 and {r[0] for r in rows} == {"100", "200"}
    assert not any("event=100" in u for u in http.urls)                  # déjà connu : pas relu
    assert "Match 300 du 2026-10-22" in caplog.text and "reprises au prochain lancement" in caplog.text


def test_rows_per_game_average_home_away_and_percentages():
    games = (dvp.game_rows("1", "2026-12-01", _summary("NO", "GS", NOP, GSW))
             + dvp.game_rows("2", "2026-12-03", _summary("GS", "NO", GSW, NOP)))
    out = dvp.rows(games, today=date(2026, 12, 10))
    assert out[0] == dvp.HEADER
    by = {(r[0], r[1], r[2]): r for r in out[1:]}
    nop_g = by[("G", "NOP", "Tous")]
    assert nop_g[3] == 2 and nop_g[4] == 57.0 and nop_g[-3] == round(100 * 18 / 31, 1) and nop_g[-1] == "2026-12-10"
    assert by[("G", "NOP", "Dom")][3] == 1 and by[("G", "NOP", "Ext")][3] == 1
    avg = by[("C", dvp.AVERAGE, "Tous")]
    assert avg[3] == 4 and avg[4] == 1.0                                  # 2 x 2 pts concédés aux C en 4 matchs-équipe
    assert [r[1] for r in out[1:4]] == [dvp.AVERAGE] * 3


def test_parse_stored_reads_back_sheet_values():
    rows = dvp.game_rows("1", "2026-12-01", _summary(home_players=NOP, away_players=GSW))
    sheet = [dvp.GAMES_HEADER] + [[str(v).replace(".", ",") for v in r] for r in rows] + [["", ""]]
    assert dvp.parse_stored(sheet) == rows


def test_update_writes_both_tabs(monkeypatch):
    written = {}
    monkeypatch.setattr("scripts.sheets.write_tab", lambda book, tab, rows, **kw: written.__setitem__(tab, rows))
    monkeypatch.setattr(dvp, "_read_tab", lambda book, tab: [])
    http = _Http({"20261015": ["1"]}, {"1": _summary(home_players=NOP, away_players=GSW)})
    games = dvp.update(None, {}, {"active_season": "2026-27"}, http=http, today=date(2026, 10, 16))
    assert len(games) == 6 and set(written) == {"dvp", "dvp_games", "game_logs"}
    assert len(written["dvp_games"]) == 1 + 6
    assert written["game_logs"][0] == dvp.LOGS_HEADER and len(written["game_logs"]) == 1 + 5   # 5 ont joué
    monkeypatch.setattr(dvp, "fetch", lambda *a, **k: ([], 0, [], 0))
    written.clear()
    assert dvp.update(None, {}, {"active_season": "2026-27"}) == [] and written == {}


def test_player_rows_one_line_per_player_who_played():
    rows = dvp.player_rows("401", "2026-12-07", _summary(home_players=NOP, away_players=GSW))
    assert len(rows) == 5                                                  # remplaçant DNP écarté
    curry = next(r for r in rows if r[5] == "Stephen Curry")
    assert curry[:8] == ["401", "2026-12-07", "GSW", "NOP", "Ext", "Stephen Curry", "G", 30.0]
    stats = dict(zip(dvp.STATS, curry[8:]))
    assert (stats["pts"], stats["fgm"], stats["fga"], stats["fg3m"], stats["ftm"]) == (47, 14, 21, 9, 10)
    assert next(r for r in rows if r[5] == "Zion Williamson")[4] == "Dom"


def test_parse_logs_reads_back_sheet_values():
    rows = dvp.player_rows("1", "2026-12-01", _summary(home_players=NOP, away_players=GSW))
    sheet = [dvp.LOGS_HEADER] + [[str(v).replace(".", ",") for v in r] for r in rows] + [["", ""]]
    assert dvp.parse_logs(sheet) == rows


def test_fetch_fills_game_logs_for_games_already_in_dvp_games():
    """dvp_games déjà à jour, game_logs vide : les matchs sont relus pour le journal seulement."""
    summary = _summary(home_players=NOP, away_players=GSW)
    stored = dvp.game_rows("1", "2026-10-15", summary)
    http = _Http({"20261015": ["1"]}, {"1": summary})
    games, added, logs, added_logs = dvp.fetch(stored, "2026-27", date(2026, 10, 16), http, logs=[])
    assert sorted(games) == sorted(stored) and added == 0
    assert added_logs == 1 and len(logs) == 5

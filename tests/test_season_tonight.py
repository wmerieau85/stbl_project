"""Bloc « Ce soir » : ajustement par la défense adverse, seuil du plafond, mise en page fixe."""
from datetime import date, datetime, timezone
from types import SimpleNamespace

import numpy as np
import pytest

from scripts.draft.pool import STATS
from scripts.season import dvp, report, tonight
from scripts.season.engine import PlayerProjection, TeamProjection

I = {s: i for i, s in enumerate(STATS)}


def _line(**stats):
    out = np.zeros(len(STATS))
    for k, v in stats.items():
        out[I[k]] = v
    return out


GUARD_LINE = _line(fgm=7, fga=15, ftm=4, fta=5, fg3m=2, reb=4, ast=6, stl=1, blk=0.5, tov=2, pts=20)


def _player(name, positions, team="ORL", st=(1, 1), lt=(10, 10), value=1.0, value_st=1.0, out_until=""):
    p = PlayerProjection(name, team, positions, "BN", True, display=name, value=value, value_st=value_st,
                         out_until=out_until)
    p.games_st_expected, p.games_st_used = st
    p.games_lt_expected, p.games_lt_used = lt
    p.per_game_st = p.per_game_lt = GUARD_LINE.copy()
    return p


def _team(players, caps):
    return TeamProjection("Commish", "EL Commodores", players, caps, {}, np.zeros(len(STATS)), 0.0,
                          np.zeros(len(STATS)), {}, None)


def _score(totals):
    """Mesure simple pour les tests : points marqués."""
    return float(totals[I["pts"]])


def test_alternatives_follow_the_cap():
    starter = _player("Titulaire", "G", st=(1, 1), lt=(0, 0))
    margin = _player("Limite", "G", st=(0, 0), lt=(5, 1))
    bench = _player("Banc", "G", st=(1, 0), lt=(0, 0))
    team = _team([starter, margin, bench], {"G": 2, "F": 0, "C": 0, "UTIL": 0})
    assert tonight.alternatives(team, starter) == (True, [(margin, 1.0)])
    plays, others = tonight.alternatives(team, bench)
    assert not plays and others == [(margin, -1.0)]
    team.caps["G"] = 5
    assert tonight.alternatives(team, bench) == (False, [])


def test_alternatives_follow_position_swaps():
    big = _player("Pivot", "F,C", st=(1, 1), lt=(0, 0))
    wing = _player("Ailier", "F", st=(0, 0), lt=(1, 1))
    guard = _player("Arrière", "G", st=(0, 0), lt=(4, 0))
    team = _team([big, wing, guard], {"G": 0, "F": 2, "C": 0, "UTIL": 0})
    assert tonight.alternatives(team, big) == (True, [])         # l'arrière (G) ne peut pas reprendre un match F


def test_gains_compare_playing_with_keeping_in_roto_points():
    starter = _player("Titulaire", "G", st=(1, 1), lt=(0, 0))
    margin = _player("Limite", "G", st=(0, 0), lt=(5, 1))
    margin.per_game_lt = _line(pts=25)                             # meilleur que le match de ce soir (20)
    team = _team([starter, margin], {"G": 2, "F": 0, "C": 0, "UTIL": 0})
    team.remaining = starter.per_game_st + margin.per_game_lt
    gain, gain0, label = tonight.gains(team, starter, starter.per_game_st, _line(pts=27), _score)
    assert gain0 == pytest.approx(-5) and gain == pytest.approx(2)
    assert label == "Limite : 1 match lt récupéré si je garde"
    bench = _player("Banc", "G", st=(1, 0), lt=(0, 0))
    team.players.append(bench)
    gain, gain0, label = tonight.gains(team, bench, bench.per_game_st, _line(pts=30), _score)
    assert gain0 == pytest.approx(-5) and gain == pytest.approx(5) and label == "Limite : 1 match lt perdu si je joue"


def _games(team, venue, pos, n, **stats):
    rows = []
    for i in range(n):
        values = [stats.get(s, 0.0) for s in dvp.STATS]
        rows.append([f"{team}{venue}{pos}{i}", "2026-12-01", team, "XXX", venue, pos] + values)
    return rows


BASE = dict(pts=50, reb=15, ast=15, fg3m=8, stl=4, blk=1.5, tov=7, fgm=20, fga=45, ftm=8, fta=10)
EASY = dict(BASE, pts=60, stl=6, fgm=22)


def test_factors_shrink_by_sample_and_compare_same_venue():
    games = _games("CHI", "Ext", "G", 12, **EASY) + _games("BOS", "Ext", "G", 12, **BASE)
    table = dvp.defense_table(games)
    f, n = tonight.factors(table, "CHI", "Ext", ["G"])
    league_pts = (60 + 50) / 2
    assert n == 12
    assert f["pts"] == pytest.approx(0.5 * (60 / league_pts - 1))
    assert f["fgp"] == pytest.approx(0.5 * (100 * 22 / 45 - 100 * 21 / 45))
    assert tonight.factors(table, "CHI", "Dom", ["G"]) == (None, 0)
    adj = tonight.adjusted(GUARD_LINE, f)
    assert adj[I["pts"]] == pytest.approx(20 * (1 + f["pts"]))
    assert adj[I["fgm"]] == pytest.approx(7 + f["fgp"] / 100 * 15) and adj[I["fga"]] == 15


def test_z_value_rises_with_a_generous_defense():
    league = {"categories": {c: 1.0 for c in ("fgp", "fg3m", "ftp", "reb", "ast", "stl", "blk", "tov", "pts")},
              "teams": 2, "roster": {"G": 2}, "zscore": {"iterations": 1, "min_gp": 0}}
    players = [SimpleNamespace(gp=10.0, per_game=GUARD_LINE * k) for k in (0.5, 0.8, 1.0, 1.2, 1.5)]
    params = tonight.z_params(SimpleNamespace(players=players), league)
    better = tonight.adjusted(GUARD_LINE, dict.fromkeys(tonight.COUNTING, 0.1) | {"fgp": 2.0, "ftp": 0.0})
    assert tonight.z_value(better, params, league) > tonight.z_value(GUARD_LINE, params, league)


@pytest.mark.parametrize("now, expected", [(datetime(2026, 12, 10, 18, 0, tzinfo=timezone.utc), date(2026, 12, 10)),
                                           (datetime(2026, 12, 11, 4, 0, tzinfo=timezone.utc), date(2026, 12, 10)),
                                           (datetime(2026, 12, 11, 7, 0, tzinfo=timezone.utc), date(2026, 12, 11))])
def test_game_day_is_new_york_date(now, expected):
    assert tonight.game_day(now) == expected


def test_rows_fixed_height_verdicts_and_absents():
    playing = _player("Jalen Suggs", "G", team="ORL", st=(1, 1), lt=(0, 0), value_st=2.0)
    weak = _player("Josh Hart", "G,F", team="NYK", st=(1, 0), lt=(5, 1), value=0.24, value_st=-1.0)
    idle = _player("Ty Jerome", "G", team="MEM", st=(0, 0), lt=(0, 0))
    hurt = _player("Chet Holmgren", "F,C", team="OKC", st=(0, 0), lt=(0, 0), out_until="2027-01-02")
    team = _team([playing, weak, idle, hurt], {"G": 2, "F": 0, "C": 0, "UTIL": 0})
    games = _games("CHI", "Ext", "G", 12, **EASY) + _games("BOS", "Ext", "G", 12, **BASE)
    fixtures = [{"home": "ORL", "away": "CHI", "start": "2026-12-11T00:00Z"},
                {"home": "CHA", "away": "NYK", "start": "2026-12-11T00:00Z"}]
    out = tonight.rows(team, games, fixtures, None, {"categories": {}}, date(2026, 12, 10), _score)
    assert len(out) == tonight.BLOCK_ROWS and out[-1] == []
    assert out[1] == tonight.HEADER
    suggs, hart = out[2], out[3]
    assert suggs[:4] == ["Jalen Suggs", "G", "vs CHI (dom.)", "01:00"] and suggs[4].startswith("CHI ext., 12 m.")
    assert suggs[tonight.HEADER.index("Verdict")] == "Jouer"
    assert suggs[tonight.HEADER.index("PTS")] > 20                       # Chicago concède plus aux G
    assert hart[2] == "@ CHA" and hart[4] == "DvP indisponible" and hart[-1] == "Garder le match"
    assert hart[tonight.HEADER.index("Match en jeu (plafond)")] == "Josh Hart : 1 match lt perdu si je joue"
    assert out[4][0] == "Sans match : Ty Jerome ; blessés : Chet Holmgren"


def test_rows_without_schedule_keep_the_height():
    team = _team([], {})
    out = tonight.rows(team, [], None, None, {}, date(2026, 12, 10), _score)
    assert len(out) == tonight.BLOCK_ROWS and "indisponible" in out[1][0]
    assert len(tonight.placeholder("x")) == tonight.BLOCK_ROWS


def test_season_reco_places_tonight_block_on_row_6():
    projection = {"expected": np.array([0.0]), "p_first": np.array([0.0]), "p_podium": np.array([0.0]),
                  "points": np.zeros((1, 0)), "values": np.zeros((1, 0))}
    team = _team([], {"G": 0, "F": 0, "C": 0, "UTIL": 0})
    block = tonight.placeholder("test")
    rows = report.season_rows({"teams": [team], "categories": [], "projection": projection,
                               "today": date(2026, 12, 10), "my_team": "Autre"}, {"season": {}}, block)
    assert rows[5] == ["Ce soir", "test"]
    assert rows[5 + tonight.BLOCK_ROWS] == ["Classement projeté"]

"""Simuler un joueur libre : stats au temps de jeu supposé, journal des matchs, gain roto et seuil."""

import numpy as np
import pytest

from scripts import config_sheet as C
from scripts.draft.pool import STATS
from scripts.season import dvp, fa_sim

from tests.test_season_moves import _league, _result

PTS = STATS.index("pts")


def _log(day, minutes, pts, name="G", event=None):
    stats = dict.fromkeys(dvp.STATS, 0.0)
    stats["pts"] = pts
    return [event or day, day, "DEN", "LAL", "Dom", name, "C", float(minutes)] + [stats[s] for s in dvp.STATS]


@pytest.fixture(autouse=True)
def _simple_values(monkeypatch):
    """Base absente des tests : minutes lt fixées ; valeur par match = points par match."""
    monkeypatch.setattr(fa_sim, "_lt_mpg", lambda league, player: 20.0)
    monkeypatch.setattr(fa_sim, "z_params", lambda pool, league: None)
    monkeypatch.setattr(fa_sim, "z_value", lambda per_game, params, league: float(per_game[PTS]))


def _fa_league(player="G", minutes="30", until="", drop=""):
    league = _league([], {"type": "auto free agent", "manager": ""})
    league["moves"]["fa_sim"] = {"player": player, "minutes": minutes, "until": until, "drop": drop}
    return league


LOGS = [_log("2026-10-20", 30, 15), _log("2026-10-25", 30, 15), _log("2026-10-28", 12, 2, name="H")]


def test_role_per_game_shrinks_recent_rate_toward_projection():
    """60 minutes récentes à 0,5 pt / min, projection 4 pts en 20 min (0,2) : poids 60 / (60 + 300) ->
    0,25 pt / min, soit 7 pts en 28 minutes."""
    lt = np.zeros(len(STATS))
    lt[PTS] = 4.0
    role = fa_sim.role_per_game(LOGS[:2], lt, 20.0, 28.0)
    assert role[PTS] == pytest.approx(7.0)
    assert fa_sim.role_per_game([], lt, 20.0, 30.0)[PTS] == pytest.approx(6.0)     # projection seule
    assert fa_sim.role_per_game([], lt, None, 30.0) is None


def test_player_log_matches_names_and_sorts_by_date():
    rows = fa_sim.player_log(list(reversed(LOGS)), ["G"])
    assert [r[1] for r in rows] == ["2026-10-20", "2026-10-25"]


def test_free_agent_at_assumed_minutes_beats_my_weakest_player():
    """G à 30 min : 7,5 pts / match (0,25 x 30) contre 2 pour B : rentable en lâchant B."""
    league = _fa_league()
    out = fa_sim.simulate(_result(league), league, LOGS)
    best = out["results"][0]
    assert best["drop"].name == "B" and best["window"] > 0 and best["season"] > 0
    assert out["minutes"] == 30 and out["window"] == 10 and out["role_games"] == pytest.approx(9.0)
    assert fa_sim.verdict(best, out) == "signer : rentable avec ce rôle jusqu'à la date"
    labels = [r[0] for r in out["stats"]]
    assert labels[:2] == ["Saison (matchs joués)", "30 derniers jours"] and labels[-1] == "Hypothèse : 30 min / match"
    assert out["stats"][-1][3] == pytest.approx(7.5)
    rows = fa_sim.rows(out)
    assert fa_sim.GAINS_HEADER in rows and fa_sim.STATS_HEADER in rows and fa_sim.LOG_HEADER in rows
    assert any(r and r[0] == "2026-10-25" for r in rows)            # journal, du plus récent au plus ancien
    assert "lâcher B" in fa_sim.console(out)


def test_low_minutes_role_is_never_profitable():
    """H (projection 1 pt en 20 min) à 10 min : moins de 1 pt / match, sous B (2) et sous sa projection :
    jamais rentable."""
    league = _fa_league(player="H", minutes="10", drop="B")
    out = fa_sim.simulate(_result(league), league, LOGS)
    (only,) = out["results"]
    assert only["drop"].name == "B" and only["needed"] is None
    assert fa_sim.verdict(only, out) == "pas rentable, même avec ce rôle toute la saison"


def test_minutes_default_to_recent_average_and_until_limits_the_window():
    league = _fa_league(minutes="", until="2026-11-04")
    out = fa_sim.simulate(_result(league), league, LOGS)
    assert out["minutes"] == 30 and not out["minutes_given"]
    assert out["window"] == 4                                        # matchs du 1er au 4 novembre


def test_my_own_player_is_compared_to_his_current_projection():
    """B (2 pts / match) déjà chez moi, à 30 min : personne lâché, gain positif face à sa projection."""
    league = _fa_league(player="B")
    out = fa_sim.simulate(_result(league), league, [_log("2026-10-20", 30, 15, name="B")])
    (only,) = out["results"]
    assert out["mine"] and only["drop"] is None and only["window"] > 0 and only["needed"] is None
    assert fa_sim.verdict(only, out).startswith("ce rôle vaut plus")
    assert any("déjà dans mon effectif" in str(c) for r in fa_sim.rows(out) for c in r)


def test_rostered_player_and_bad_settings_are_refused():
    league = _league([], {"type": "auto free agent", "manager": ""})
    other = next(t for t in _result(league)["teams"] if t.manager != league["draft"]["my_team"])
    league = _fa_league(player=other.players[0].name)
    with pytest.raises(fa_sim.FaSimError, match=f"effectif de {other.manager}"):
        fa_sim.simulate(_result(league), league, LOGS)
    with pytest.raises(fa_sim.FaSimError, match="Minutes"):
        fa_sim.settings_of(_fa_league(minutes="trente"))
    with pytest.raises(fa_sim.FaSimError, match="Until"):
        fa_sim.settings_of(_fa_league(until="demain"))
    assert fa_sim.settings_of(_fa_league(until="10/01/2027"))["until"].isoformat() == "2027-01-10"
    assert fa_sim.wanted(_fa_league()) and not fa_sim.wanted(_fa_league(player=""))


def test_settings_rows_are_read():
    cfg, _ = C.parse_rows(C.build_rows() + [["Moves | Free agent sim", "Player", "Jaylin Sellers"],
                                            ["Moves | Free agent sim", "Minutes", "28"],
                                            ["Moves | Free agent sim", "Until", "2027-01-10"]])
    conf = cfg["league"]["moves"]["fa_sim"]
    assert (conf["player"], conf["minutes"], conf["until"]) == ("Jaylin Sellers", "28", "2027-01-10")


def test_simulate_command_writes_fa_sim_tab_without_trade(monkeypatch, tmp_path):
    """Saison > Simuler un mouvement, Moves | Team vides : seul l'onglet fa_sim est écrit."""
    from scripts.season import __main__ as season_main

    written = {}
    monkeypatch.setattr("scripts.sheets.write_tab", lambda book, tab, rows, **kw: written.__setitem__(tab, rows))
    monkeypatch.setattr(fa_sim, "load_logs", lambda book, league: LOGS)
    monkeypatch.setattr(season_main, "EXPORTS_DIR", str(tmp_path))
    league = _fa_league()
    assert season_main._simulate(_result(league), {"active_season": "2026-27"}, league, object()) == 0
    assert set(written) == {"fa_sim"} and written["fa_sim"][0][0].startswith("Simuler un joueur libre")

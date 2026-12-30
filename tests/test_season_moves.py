"""Simulation de mouvements : échanges (dans les deux sens), tolérance de valeur, joueurs libres, réglages."""

from datetime import date

import numpy as np
import pytest

from scripts import config_sheet as C
from scripts.draft.pool import STATS, Player, Pool
from scripts.season import moves
from scripts.season.engine import project_team, standings_projection

TODAY = date(2026, 10, 31)
GAMES = [(f"2026-11-{d:02d}", "DEN", "LAL") for d in range(1, 11)]
ROSTERS = {"Moi": ["A", "B"], "Rival": ["C", "D"], "Autre": ["E", "F"]}
VALUES = {"A": 5, "B": 2, "C": 9, "D": 3, "E": 6, "F": 5, "G": 4, "H": 1}    # G, H : joueurs libres
# remplacement = 6e meilleur (6 joueurs dans les effectifs) = 3 : valeurs A 2, B 0, C 6, D 0


def _player(idx, name, value):
    per_game = np.zeros(len(STATS))
    per_game[STATS.index("pts")] = value
    return Player(idx=idx, player_id=idx, name=name, team="DEN", positions="C", gp=10, per_game=per_game,
                  value_avg=float(value), value_tot=float(value), rank_tot=idx, adp=None, market=idx)


def _league(players, compare, tolerance=1.0, side="Moi", minimum=0):
    return {"games": {"per_slot": 82}, "roster": {"C": 2}, "draft": {"my_team": "Moi"},
            "season": {"simulations": 50},
            "moves": {"value_tolerance": tolerance, "max_results": 20, "min_results": minimum, "fa_results": 6, "fa_shortlist": 15, "min_gain": 0,
                      "players": [{"manager": side, "player": p} for p in players], "compare": compare}}


def _result(league, cap=20):
    pool = Pool([_player(i, n, v) for i, (n, v) in enumerate(VALUES.items())])
    teams = []
    for manager, names in ROSTERS.items():
        roster = {"players": [{"player": n, "nba_team": "DEN", "positions": "C", "slot": "C"} for n in names],
                  "games": {"C": {"remaining": cap}}}
        teams.append(project_team(manager, manager, roster, None, pool, None, GAMES, TODAY, 15, league))
    cats, weights = ["pts"], [1.0]
    return {"teams": teams, "categories": cats, "weights": weights,
            "projection": standings_projection(teams, cats, weights, sims=50),
            "context": {"lt_pool": pool, "st_pool": None, "games": GAMES, "today": TODAY, "horizon": 15,
                        "league": league}}


def _names(players):
    return [p.name for p in players]


def test_trades_are_sorted_by_my_gain_then_balance():
    league = _league(["B"], {"type": "manager", "manager": "Rival"})
    out = moves.simulate(_result(league), league)
    assert out["tested"] == 2 and out["kept"] == 2
    # B contre C (valeur 60, écart 100 %) me rapporte le plus : en tête, devant B contre D (écart 0 %)
    assert [_names(m.recv) for m in out["moves"]] == [["C"], ["D"]]
    assert out["moves"][0].my_gain > out["moves"][1].my_gain and out["moves"][0].partner_gain < 0
    assert all(not m.out_of_tolerance for m in out["moves"]) and out["moves"][0].p_first is not None


def test_minimum_results_are_completed_out_of_tolerance():
    league = _league(["A"], {"type": "manager", "manager": "Rival"}, tolerance=0.10)
    out = moves.simulate(_result(league), league)
    # A (valeur 2 x 10 matchs) contre C (6 x 10) : écart 67 % ; contre D (0) : 100 %
    assert out["tested"] == 2 and out["kept"] == 0 and out["moves"] == []
    league["moves"]["min_results"] = 10
    out = moves.simulate(_result(league), league)
    assert [_names(m.recv) for m in out["moves"]] == [["C"], ["D"]]
    assert all(m.out_of_tolerance for m in out["moves"])
    assert "hors tolérance" in [cell for r in moves.rows(out) for cell in r]
    league["moves"]["value_tolerance"] = 0.70
    out = moves.simulate(_result(league), league)
    assert [(m.out_of_tolerance, _names(m.recv)) for m in out["moves"]] == [(False, ["C"]), (True, ["D"])]


def test_players_of_the_other_manager_are_compared_with_mine():
    league = _league(["C"], {"type": "manager", "manager": "Rival"}, side="Rival")
    out = moves.simulate(_result(league), league)
    assert out["tested"] == 2
    assert sorted(_names(m.give)[0] for m in out["moves"]) == ["A", "B"]
    assert all(_names(m.recv) == ["C"] for m in out["moves"])
    assert _names(max(out["moves"], key=lambda m: m.my_gain).give) == ["B"]   # céder B pour C : meilleur gain


def test_received_players_only_get_the_games_my_lineup_gives_them():
    """Plafond de 15 matchs au poste C : A (5) joue 10 matchs, B (2) les 5 restants. Recevoir C (9) contre B :
    C prend 10 matchs, A n'en garde que 5."""
    league = _league(["B"], {"type": "manager", "manager": "Rival"})
    out = moves.simulate(_result(league, cap=15), league)
    move = next(m for m in out["moves"] if _names(m.recv) == ["C"])
    # matchs du 1er au 10 novembre, horizon court de 15 jours : tous en st
    assert move.recv_detail == [("C", 10.0, 10.0, 10.0, 0.0)] and move.lineup_changes == [("A", -5.0)]
    # points : C 9 x 10 + A 5 x 5 au lieu de A 5 x 10 + B 2 x 5 -> +55
    assert move.stat_delta.tolist() == pytest.approx([55.0])
    rows = moves.rows(out)
    header = next(r for r in rows if r and r[0] == "#")
    row = next(r for r in rows if r and r[0] == 1 + out["moves"].index(move))
    assert "C 10/10 (st 10 + lt 0)" in row and "A -5" in row
    assert row[header.index("PTS (stats)")] == 55.0


def test_free_agents_best_replacement_first():
    league = _league(["B"], {"type": "free agent", "manager": ""})
    out = moves.simulate(_result(league), league)
    assert [_names(m.recv) for m in out["moves"]] == [["G"], ["H"]]
    assert out["moves"][0].my_gain > 0 > out["moves"][1].my_gain
    rows = moves.rows(out)
    assert rows[moves.HEADER_ROW - 1][:3] == ["#", "Je cède", "Je reçois"]
    assert rows[moves.HEADER_ROW][8:10] == ["joueurs libres", "rentable même au niveau lt"]


def test_identity_move_has_no_gain():
    league = _league(["B"], {"type": "manager", "manager": "Rival"})
    sim = moves.Simulator(_result(league), league)
    me = sim.index("Moi")
    _, points = sim.evaluate(me, [moves._entry(p) for p in sim.teams[me].players])
    assert abs(points[me].sum() - sim.base_total[me]) < 1e-9


@pytest.mark.parametrize("players,compare,side,message", [
    ([], {"type": "manager", "manager": "Rival"}, "Moi", "Aucun joueur"),
    (["C"], {"type": "free agent"}, "Rival", "doivent être les miens"),
    (["E"], {"type": "manager", "manager": "Rival"}, "Autre", "attendu Moi ou Rival"),
    (["B"], {}, "Moi", "Moves | Compare"),
    (["Z"], {"type": "manager", "manager": "Rival"}, "Moi", "absent de l'effectif"),
    (["B"], {"type": "manager", "manager": "Inconnu"}, "Moi", "absent des effectifs"),
])
def test_invalid_settings_are_explained(players, compare, side, message):
    league = _league(players, compare, side=side)
    with pytest.raises(moves.MovesError, match=message):
        moves.simulate(_result(league), league)


def test_settings_rows_are_parsed():
    rows = [["Moves | Player 1", "Commish", "Jalen Suggs"], ["Moves | Player 2", "Commish", "Darryn Peterson"],
            ["Moves | Player 3", "Commish", ""], ["Moves | Compare", "manager", "Cliffy"],
            ["Optim | Moves", "Value tolerance", "15%"]]
    cfg, _ = C.parse_rows(C.build_rows() + rows)
    m = cfg["league"]["moves"]
    assert m["players"] == [{"manager": "Commish", "player": "Jalen Suggs"},
                            {"manager": "Commish", "player": "Darryn Peterson"}]
    assert m["compare"] == {"type": "manager", "manager": "Cliffy"} and m["value_tolerance"] == pytest.approx(0.15)
    cfg, _ = C.parse_rows(C.build_rows() + [["Moves | Compare", "Free Agent", ""]])
    assert cfg["league"]["moves"]["compare"] == {"type": "free agent", "manager": ""}


# --- Recherche auto -----------------------------------------------------------------------------

AUTO_ROSTERS = {"Moi": ["P1", "P2", "R1"], "Rival": ["R2", "R3", "P3"], "Autre": ["M1", "M2", "M3"]}
# P = points, R = rebonds, M = mixte ; (pts, reb, valeur) ; Z joueur libre : remplacement = 9e = 5
AUTO_STATS = {"P1": (20, 2, 6), "P2": (18, 2, 5.5), "R1": (4, 6, 5), "R2": (4, 12, 6), "R3": (4, 11, 5.5),
              "P3": (12, 2, 5), "M1": (12, 7, 6), "M2": (11, 7, 5.5), "M3": (12, 6, 5), "Z": (1, 1, 1)}


def _auto_result(league, cap=30):
    players = []
    for i, (name, (pts, reb, value)) in enumerate(AUTO_STATS.items()):
        per_game = np.zeros(len(STATS))
        per_game[STATS.index("pts")], per_game[STATS.index("reb")] = pts, reb
        players.append(Player(idx=i, player_id=i, name=name, team="DEN", positions="C", gp=10, per_game=per_game,
                              value_avg=float(value), value_tot=float(value), rank_tot=i, adp=None, market=i))
    pool = Pool(players)
    teams = []
    for manager, names in AUTO_ROSTERS.items():
        roster = {"players": [{"player": n, "nba_team": "DEN", "positions": "C", "slot": "C"} for n in names],
                  "games": {"C": {"remaining": cap}}}
        teams.append(project_team(manager, manager, roster, None, pool, None, GAMES, TODAY, 15, league))
    cats, weights = ["pts", "reb"], [1.0, 1.0]
    return {"teams": teams, "categories": cats, "weights": weights,
            "projection": standings_projection(teams, cats, weights, sims=50),
            "context": {"lt_pool": pool, "st_pool": None, "games": GAMES, "today": TODAY, "horizon": 15,
                        "league": league}}


def _auto_league(manager=""):
    league = _league([], {"type": "auto", "manager": manager}, tolerance=0.10)
    league["roster"] = {"C": 3}
    league["moves"].update(auto_max_players=2, auto_shortlist=40, auto_min_partner_gain=0.0)
    return league


def test_auto_finds_win_win_trades_without_players():
    league = _auto_league()
    out = moves.simulate(_auto_result(league), league)
    assert out["mode"] == "auto" and out["partners"] == ["Rival", "Autre"] and out["moves"]
    assert all(m.my_gain > 0 and m.partner_gain >= 0 for m in out["moves"])
    # du meilleur gain pour moi au moins bon, puis du plus équitable au moins équitable
    assert [moves.display_order(m) for m in out["moves"]] == sorted(moves.display_order(m) for m in out["moves"])
    best = out["moves"][0]
    # j'ai trop de points et pas de rebonds : je cède un marqueur contre un rebondeur
    assert best.partner_name == "Rival" and _names(best.give)[0].startswith("P") and "R2" in _names(best.recv)
    rows = moves.rows(out)
    header = next(r for r in rows if r and r[0] == "#")
    assert header[8] == "Manager" and header[7] == "Gain roto (partenaire)"
    assert next(r for r in rows if r and r[0] == 1)[8] == "Rival"
    assert "Rival" in moves.console(out)


def test_auto_can_target_one_manager_and_respects_partner_gain():
    league = _auto_league("Autre")
    out = moves.simulate(_auto_result(league), league)
    assert out["partners"] == ["Autre"] and all(m.partner_name == "Autre" for m in out["moves"])
    league = _auto_league()
    league["moves"]["auto_min_partner_gain"] = 100.0
    out = moves.simulate(_auto_result(league), league)
    assert out["moves"] == [] and "aucun échange gagnant-gagnant" in str(moves.rows(out))


def test_auto_screen_is_close_to_the_exact_simulation():
    league = _auto_league("Rival")
    sim = moves.Simulator(_auto_result(league), league)
    me, partner = sim.index("Moi"), sim.index("Rival")
    found, tested = moves._screen(sim, me, partner, 1, 1.0)
    assert tested == 9 and len(found) == 9
    for gain, partner_gain, give, recv in found:
        mine = [moves._entry(x) for x in sim.teams[me].players if x is not give[0]] + [moves._entry(recv[0])]
        theirs = [moves._entry(x) for x in sim.teams[partner].players if x is not recv[0]] + [moves._entry(give[0])]
        _, points = sim.evaluate(me, mine, partner, theirs)
        assert gain == pytest.approx(points[me].sum() - sim.base_total[me], abs=0.05)


def test_auto_setting_is_parsed():
    cfg, _ = C.parse_rows(C.build_rows() + [["Moves | Compare", "Auto", ""],
                                            ["Optim | Moves", "Auto max players", "3"]])
    m = cfg["league"]["moves"]
    assert m["compare"] == {"type": "auto", "manager": ""} and m["auto_max_players"] == 3


def test_auto_screen_respects_full_lineups():
    # plafond de 20 matchs pour 3 joueurs : R1 est remplaçant chez moi, P3 chez Rival
    league = _auto_league("Rival")
    sim = moves.Simulator(_auto_result(league, cap=20), league)
    me, partner = sim.index("Moi"), sim.index("Rival")
    found = {(give[0].name, recv[0].name): gain for gain, _, give, recv in moves._screen(sim, me, partner, 1, 1.0)[0]}
    # céder un remplaçant contre un joueur qui ne serait pas titulaire ne rapporte rien (avant : tous ses matchs
    # attendus étaient ajoutés)
    assert found[("R1", "P3")] == pytest.approx(0.0, abs=0.05)
    assert found[("P2", "P3")] == pytest.approx(0.0, abs=0.05)
    # céder un titulaire contre un meilleur joueur : même gain que la simulation exacte
    give = next(x for x in sim.teams[me].players if x.name == "P2")
    recv = next(x for x in sim.teams[partner].players if x.name == "R2")
    mine = [moves._entry(x) for x in sim.teams[me].players if x is not give] + [moves._entry(recv)]
    theirs = [moves._entry(x) for x in sim.teams[partner].players if x is not recv] + [moves._entry(give)]
    _, points = sim.evaluate(me, mine, partner, theirs)
    assert found[("P2", "R2")] == pytest.approx(points[me].sum() - sim.base_total[me], abs=0.05)


def test_auto_completes_with_trades_where_partner_loses():
    league = _auto_league()
    league["moves"]["min_results"] = 10
    out = moves.simulate(_auto_result(league, cap=20), league)
    assert out["win_win"] == 0 and out["moves"]
    assert all(m.partner_loses and m.my_gain > 0 and m.partner_gain < 0 for m in out["moves"])
    rows = moves.rows(out)
    header = next(r for r in rows if r and r[0] == "#")
    first = next(r for r in rows if r and r[0] == 1)
    assert first[header.index("Statut")] == "il perd des points"
    assert "[il perd des points]" in moves.console(out)


def test_auto_shows_one_trade_per_effect_on_my_team():
    league = _auto_league()
    league["moves"]["min_results"] = 10
    sim_out = moves.simulate(_auto_result(league, cap=20), league)
    sim = moves.Simulator(_auto_result(league, cap=20), league)
    me = sim.index("Moi")
    cores = [moves._core(sim, me, m) for m in sim_out["moves"]]
    assert len(cores) == len(set(cores))


def test_auto_interleaves_trade_sizes():
    assert moves._interleave([[1, 2, 3], ["a"], ["x", "y"]]) == [1, "a", "x", 2, "y", 3]


def _result_slots(league, slots, cap=20):
    """Comme _result, avec le poste Yahoo de mes joueurs (ex. IL)."""
    result = _result(league, cap)
    pool = result["context"]["lt_pool"]
    roster = {"players": [{"player": n, "nba_team": "DEN", "positions": "C", "slot": slots.get(n, "C")}
                          for n in ROSTERS["Moi"]], "games": {"C": {"remaining": cap}}}
    result["teams"][0] = project_team("Moi", "Moi", roster, None, pool, None, GAMES, TODAY, 15, league)
    return result


def test_auto_free_agents_find_who_to_drop_and_who_to_add():
    """Moi : A (5) et B (2), plafond plein ; libres : G (4), H (1). Seul « lâcher B, prendre G » fait gagner."""
    league = _league([], {"type": "auto free agent", "manager": ""})
    out = moves.simulate(_result(league), league)
    assert out["mode"] == "auto free agent" and out["drops"] == 2 and out["free_count"] == 2
    assert out["tested"] == 4
    assert [(_names(m.give), _names(m.recv)) for m in out["moves"]] == [(["B"], ["G"])]
    assert out["moves"][0].my_gain > 0 and out["moves"][0].stat_delta.tolist() == pytest.approx([20.0])
    rows = moves.rows(out)
    assert any("recherche auto de joueurs libres" in str(c) for r in rows for c in r)
    assert "lâcher B, prendre G" in moves.console(out)


def test_auto_free_agents_never_drop_an_injured_reserve_player():
    """B en poste IL : le lâcher ne libère pas de place ; lâcher A pour G fait perdre : rien à proposer."""
    league = _league([], {"type": "auto free agent", "manager": ""})
    out = moves.simulate(_result_slots(league, {"B": "IL"}), league)
    assert out["drops"] == 1 and out["moves"] == []
    assert any("aucun joueur libre ne me fait gagner" in str(c) for r in moves.rows(out) for c in r)


def test_auto_free_agent_setting_is_read():
    cfg, _ = C.parse_rows(C.build_rows() + [["Moves | Compare", "Auto Free Agent", ""]])
    assert cfg["league"]["moves"]["compare"] == {"type": "auto free agent", "manager": ""}


def test_display_order_gain_first_then_balance():
    from types import SimpleNamespace as M

    rows = [M(name="équitable", my_gain=2.004, trade_diff=0.01), M(name="gros gain", my_gain=3.0, trade_diff=-0.09),
            M(name="déséquilibré", my_gain=2.0, trade_diff=0.08)]
    # gains égaux au centième (2,004 et 2,0) : départagés par l'écart de valeur
    assert [m.name for m in sorted(rows, key=moves.display_order)] == ["gros gain", "équitable", "déséquilibré"]


def test_auto_free_agents_min_gain():
    """Un mouvement qui gagne moins que Min gain n'est pas affiché (égalités de lineup, ex. Cam Spencer)."""
    league = _league([], {"type": "auto free agent", "manager": ""})
    gain = moves.simulate(_result(league), league)["moves"][0].my_gain
    league["moves"]["min_gain"] = gain + 0.01
    out = moves.simulate(_result(league), league)
    assert out["moves"] == [] and out["min_gain"] == pytest.approx(gain + 0.01)
    league["moves"]["min_gain"] = gain - 0.01
    assert len(moves.simulate(_result(league), league)["moves"]) == 1


def test_min_gain_setting():
    assert moves.min_move_gain({}) == moves.MIN_GAIN == 0.25
    assert moves.min_move_gain({"min_gain": "0,5"}) == 0.5
    assert moves.min_move_gain({"min_gain": 0}) == 1e-6          # 0 : tout gain positif est gardé
    assert moves.min_move_gain({"min_gain": "abc"}) == 0.25
    cfg, _ = C.parse_rows(C.build_rows() + [["Optim | Moves", "Min gain", "0,1"]])
    assert cfg["league"]["moves"]["min_gain"] == 0.1


def test_auto_free_agents_tie_drops_the_lowest_value_and_lists_the_other():
    """Moi : A (8), B (5) alignés, H (4,5) remplaçant ; libre : G (6). Lâcher B ou H pour G donne le même
    lineup (A et G jouent) : on lâche le moins utile (H, sous le niveau de remplacement), B est cité."""
    league = _league([], {"type": "auto free agent", "manager": ""})
    values = {"A": 8, "B": 5, "H": 4.5, "C": 9, "D": 4.6, "G": 6}
    pool = Pool([_player(i, n, v) for i, (n, v) in enumerate(values.items())])
    teams = []
    for manager, names in {"Moi": ["A", "B", "H"], "Rival": ["C", "D"]}.items():
        roster = {"players": [{"player": n, "nba_team": "DEN", "positions": "C", "slot": "C"} for n in names],
                  "games": {"C": {"remaining": 20}}}
        teams.append(project_team(manager, manager, roster, None, pool, None, GAMES, TODAY, 15, league))
    result = {"teams": teams, "categories": ["pts"], "weights": [1.0],
              "projection": standings_projection(teams, ["pts"], [1.0], sims=50),
              "context": {"lt_pool": pool, "st_pool": None, "games": GAMES, "today": TODAY, "horizon": 15,
                          "league": league}}
    out = moves.simulate(result, league)
    best = out["moves"][0]
    assert _names(best.recv) == ["G"] and _names(best.give) == ["H"]
    assert [_names(a) for a in best.alternatives] == [["B"]]
    assert "lâcher H (ou B, même gain), prendre G" in moves.console(out)
    assert any(r and r[0] == 1 and r[1] == "H (ou B, même gain)" for r in moves.rows(out))


def test_moves_reco_layout_is_the_same_for_every_mode():
    """Même en-tête, même ligne, mêmes colonnes quel que soit le type (formules d'un autre onglet)."""
    layouts = []
    for compare, players in (({"type": "manager", "manager": "Rival"}, ["B"]), ({"type": "free agent", "manager": ""}, ["B"]),
                             ({"type": "auto free agent", "manager": ""}, [])):
        league = _league(players, compare)
        out = moves.simulate(_result(league), league)
        rows = moves.rows(out)
        header = rows[moves.HEADER_ROW - 1]
        layouts.append(header)
        first = rows[moves.HEADER_ROW]
        assert first[0] == 1 and len(first) == len(header)
        assert first[header.index("Gain roto (moi)")] == round(out["moves"][0].my_gain, 2)
    league = _auto_league()
    out = moves.simulate(_auto_result(league), league)
    rows = moves.rows(out)
    layouts.append(rows[moves.HEADER_ROW - 1])
    assert rows[moves.HEADER_ROW][8] == out["moves"][0].partner_name
    assert all(h[:len(moves.FIXED_COLUMNS)] == list(moves.FIXED_COLUMNS) for h in layouts)
    assert layouts[0] == layouts[1] == layouts[2]


def test_auto_free_agents_skip_players_never_aligned(monkeypatch):
    """Un joueur libre jamais aligné (ici : seuil de matchs relevé) n'est pas proposé."""
    league = _league([], {"type": "auto free agent", "manager": ""})
    assert moves.simulate(_result(league), league)["moves"]
    monkeypatch.setattr(moves, "MIN_RECV_GAMES", 11)          # G n'a que 10 matchs alignés
    assert moves.simulate(_result(league), league)["moves"] == []


@pytest.mark.parametrize("players,side,compare,expected", [
    (["B"], "Moi", {"type": "trade", "manager": "Rival"}, {"type": "manager", "manager": "Rival"}),
    (["C"], "Rival", {"type": "trade", "manager": ""}, {"type": "manager", "manager": "Rival"}),   # ses joueurs
    ([], "Moi", {"type": "trade", "manager": "Rival"}, {"type": "auto", "manager": "Rival"}),
    (["B"], "Moi", {"type": "trade", "manager": ""}, {"type": "auto", "manager": "", "players": ["B"]}),
    ([], "Moi", {"type": "trade", "manager": ""}, {"type": "auto", "manager": ""}),
    (["B"], "Moi", {"type": "free agent", "manager": ""}, {"type": "free agent", "manager": ""}),
    ([], "Moi", {"type": "free agent", "manager": ""}, {"type": "auto free agent", "manager": ""}),
    (["B"], "Moi", {"type": "auto", "manager": ""}, {"type": "auto", "manager": ""}),            # ancien type
])
def test_simplified_compare_types(players, side, compare, expected):
    league = _league(players, compare, side=side)
    assert moves.resolve_compare(league)["moves"]["compare"] == expected


def test_trade_with_my_players_and_no_manager_searches_all_managers_around_them():
    league = _auto_league()
    league["moves"]["compare"] = {"type": "trade", "manager": ""}
    league["moves"]["players"] = [{"manager": "Moi", "player": "P1"}, {"manager": "Moi", "player": "P2"}]
    out = moves.simulate(_auto_result(league), league)
    assert out["mode"] == "auto" and out["partners"] == ["Rival", "Autre"] and out["moves"]
    assert all(set(_names(m.give)) <= {"P1", "P2"} for m in out["moves"])       # jamais R1
    assert _names(out["fixed"]) == ["P1", "P2"] and out["max_players"] == 2
    rows = moves.rows(out)
    assert rows[moves.HEADER_ROW - 1][0] == "#"                                 # en-tête toujours en ligne 9
    assert any(r and r[0] == "Joueurs proposés" for r in rows[:moves.HEADER_ROW])
    league["moves"]["players"] = [{"manager": "Moi", "player": "P1"}]
    out = moves.simulate(_auto_result(league), league)
    assert all(_names(m.give) == ["P1"] for m in out["moves"]) and out["max_players"] == 1


def test_search_around_my_players_falls_back_on_small_losses():
    """P1 seul : aucun échange ne me fait gagner ; complétés par ceux où je perds au plus Auto max loss."""
    league = _auto_league()
    league["moves"].update(compare={"type": "trade", "manager": ""}, min_results=10, auto_max_loss=1.0,
                           players=[{"manager": "Moi", "player": "P1"}])
    out = moves.simulate(_auto_result(league), league)
    assert out["moves"] and all(m.tier == "small loss" and -1.0 <= m.my_gain < -moves.NEUTRAL for m in out["moves"])
    assert [m.my_gain for m in out["moves"]] == sorted((m.my_gain for m in out["moves"]), reverse=True)
    rows = moves.rows(out)
    first = rows[moves.HEADER_ROW]
    assert first[0] == 1 and "je perds un peu" in first
    league["moves"]["auto_max_loss"] = 0.2
    out = moves.simulate(_auto_result(league), league)
    assert out["moves"] == [] and "Auto max loss" in moves.rows(out)[moves.HEADER_ROW][1]


def test_trade_without_players_runs_the_auto_search():
    league = _auto_league("Rival")
    league["moves"]["compare"] = {"type": "trade", "manager": "Rival"}
    out = moves.simulate(_auto_result(league), league)
    assert out["mode"] == "auto" and out["partners"] == ["Rival"]


def test_compare_trade_setting_is_read():
    cfg, _ = C.parse_rows(C.build_rows() + [["Moves | Compare", "Trade", "Pierre"]])
    assert cfg["league"]["moves"]["compare"] == {"type": "trade", "manager": "Pierre"}


# --- Simuler un mouvement (Moves | Team 1 / Team 2) ---------------------------------------------

def _sim_league(team1, team2):
    league = _league([], {})
    league["moves"]["simulate"] = {"team1": team1, "team2": team2}
    return league


def test_simulated_trade_matches_the_trade_search():
    """Moi cède B contre C (Rival) : même gain que l'échange équivalent de la recherche manager."""
    league = _sim_league(["B"], ["C"])
    out = moves.simulate_trade(_result(league), league)
    m = out["move"]
    assert out["team1"]["manager"] == "Moi" and out["team2"]["manager"] == "Rival" and out["team1"]["is_me"]
    ref = _league(["B"], {"type": "manager", "manager": "Rival"})
    best = next(x for x in moves.simulate(_result(ref), ref)["moves"] if _names(x.recv) == ["C"])
    assert m.my_gain == pytest.approx(best.my_gain) and m.partner_gain == pytest.approx(best.partner_gain)
    assert out["team1"]["after"] - out["team1"]["before"] == pytest.approx(m.my_gain)


def test_simulated_trade_between_two_other_managers():
    league = _sim_league(["C"], ["E"])
    out = moves.simulate_trade(_result(league), league)
    assert (out["team1"]["manager"], out["team2"]["manager"], out["team1"]["is_me"]) == ("Rival", "Autre", False)
    assert _names(out["move"].give) == ["C"] and _names(out["move"].recv) == ["E"]
    assert out["team2"]["after"] - out["team2"]["before"] == pytest.approx(out["move"].partner_gain)


def test_simulated_free_agent_move_and_uneven_trade():
    league = _sim_league(["B"], ["G"])                        # G, H : joueurs libres
    out = moves.simulate_trade(_result(league), league)
    assert out["free_agents"] and out["team2"] is None and out["move"].partner_gain is None
    auto = _league([], {"type": "auto free agent", "manager": ""})
    best = moves.simulate(_result(auto), auto)["moves"][0]
    assert (_names(best.give), _names(best.recv)) == (["B"], ["G"])
    assert out["move"].my_gain == pytest.approx(best.my_gain)
    league = _sim_league(["A", "B"], ["C"])                   # 2 contre 1
    out = moves.simulate_trade(_result(league), league)
    assert _names(out["move"].give) == ["A", "B"] and _names(out["move"].recv) == ["C"]


@pytest.mark.parametrize("team1,team2,message", [
    ([], ["C"], "au moins un joueur"),
    (["A", "C"], ["E"], "même manager"),
    (["A"], ["B"], "tous les joueurs sont chez Moi"),
    (["G"], ["A"], "joueurs libres"),
    (["A", "A"], ["C"], "listé deux fois"),
    (["A"], ["Inconnu Total"], "introuvable"),
])
def test_simulated_trade_errors(team1, team2, message):
    league = _sim_league(team1, team2)
    with pytest.raises(moves.MovesError, match=message):
        moves.simulate_trade(_result(league), league)


def test_simulation_block_layout():
    league = _sim_league(["B"], ["C"])
    rows = moves.simulation_rows(moves.simulate_trade(_result(league), league))
    assert rows[moves.HEADER_ROW - 1][:len(moves.FIXED_COLUMNS)] == list(moves.FIXED_COLUMNS)
    row = rows[moves.HEADER_ROW]
    assert row[:3] == [1, "B", "C"] and row[8] == "Rival" and len(row) == len(rows[moves.HEADER_ROW - 1])
    assert rows[0][0].startswith("Simulation d'un mouvement") and moves.SIM_ROW > moves.HEADER_ROW + 25


def test_simulation_settings_rows():
    cfg, _ = C.parse_rows(C.build_rows() + [["Moves | Team 1", "Player 1", "Kris Dunn"],
                                            ["Moves | Team 1", "Player 3", "Jalen Suggs"],
                                            ["Moves | Team 2", "Player 1", "Tyler Herro"]])
    assert cfg["league"]["moves"]["simulate"] == {"team1": ["Kris Dunn", "Jalen Suggs"], "team2": ["Tyler Herro"]}


# --- Valeur perçue (Optim | Moves | Value basis) ------------------------------------------------

def _real_pool(gp_a=10):
    """Stats réelles de la saison : A bien meilleur que projeté (9 contre 5), C moins bon (2 contre 9)."""
    real = {"A": 9, "B": 2, "C": 2, "D": 3, "E": 6, "F": 5, "G": 4, "H": 1}
    players = [_player(i, n, v) for i, (n, v) in enumerate(real.items())]
    players[0].gp = gp_a
    return Pool(players)


def _perceived_sim(basis="perceived", gp_a=10):
    league = _league(["B"], {"type": "manager", "manager": "Rival"})
    league["moves"]["value_basis"] = basis
    result = _result(league)
    result["context"]["season_pool"] = _real_pool(gp_a)
    return moves.Simulator(result, league), result


def test_perceived_value_real_per_game_times_games_ahead():
    sim, result = _perceived_sim()
    a = sim.find_on(result["teams"][0], "A")
    c = sim.find_on(result["teams"][1], "C")
    # remplacement : 6e valeur (6 joueurs dans les effectifs) = 3 en projeté, 2 en réel
    assert sim.value(a) == pytest.approx((5 - 3) * 10) and sim.perceived(a) == pytest.approx((9 - 2) * 10)
    assert sim.value(c) == pytest.approx((9 - 3) * 10) and sim.perceived(c) == pytest.approx(0.0)
    assert sim.trade_value(a) == sim.perceived(a)
    sim, result = _perceived_sim(gp_a=2)                       # 2 matchs sur 5 : 40 % réel, 60 % projeté
    a = sim.find_on(result["teams"][0], "A")
    assert sim.perceived(a) == pytest.approx((0.4 * 7 + 0.6 * 2) * 10)


def test_projected_basis_and_no_real_data_keep_projected_values():
    sim, result = _perceived_sim("projected")
    a = sim.find_on(result["teams"][0], "A")
    assert sim.trade_value(a) == sim.value(a)
    league = _league(["B"], {"type": "manager", "manager": "Rival"})
    plain = moves.Simulator(_result(league), league)          # pas de phase season : valeur projetée
    a = plain.find_on(plain.teams[0], "A")
    assert plain.trade_value(a) == plain.value(a)


def test_perceived_values_shown_at_the_end_of_each_row():
    sim, result = _perceived_sim()
    league = sim.league
    out = moves.simulate(result, league)
    rows = moves.rows(out)
    header, first = rows[moves.HEADER_ROW - 1], rows[moves.HEADER_ROW]
    assert header[-7:-4] == list(moves.PERCEIVED_COLUMNS) and len(first) == len(header)
    assert header[-4:] == list(moves.ROLE_COLUMNS)
    m = out["moves"][0]
    assert first[-7:-5] == [round(m.perceived_give, 1), round(m.perceived_recv, 1)]
    assert header[:len(moves.FIXED_COLUMNS)] == list(moves.FIXED_COLUMNS)    # colonnes fixes inchangées


def test_value_basis_setting():
    cfg, _ = C.parse_rows(C.build_rows() + [["Optim | Moves", "Value basis", "projected"]])
    assert cfg["league"]["moves"]["value_basis"] == "projected"


def _role_result(league, horizon):
    """G : 1 pt par match en lt, 4 en forme récente (st) ; matchs du 1er au 10 novembre, horizon court de
    `horizon` jours. Moi : A (5) et B (2), plafond de 20 matchs (tous alignés)."""
    lt_values = dict(VALUES, G=1, H=0.5)
    st_values = dict(lt_values, G=4)
    lt = Pool([_player(i, n, v) for i, (n, v) in enumerate(lt_values.items())])
    st = Pool([_player(i, n, v) for i, (n, v) in enumerate(st_values.items())])
    teams = []
    for manager, names in ROSTERS.items():
        roster = {"players": [{"player": n, "nba_team": "DEN", "positions": "C", "slot": "C"} for n in names],
                  "games": {"C": {"remaining": 20}}}
        teams.append(project_team(manager, manager, roster, None, lt, st, GAMES, TODAY, horizon, league))
    return {"teams": teams, "categories": ["pts"], "weights": [1.0],
            "projection": standings_projection(teams, ["pts"], [1.0], sims=50),
            "context": {"lt_pool": lt, "st_pool": st, "games": GAMES, "today": TODAY, "horizon": horizon,
                        "league": league}}


def test_free_agent_bet_needs_games_of_recent_form():
    """Horizon court de 2 jours (2 matchs en st) : lâcher B (2 x 10) pour G (4 x 2 + 1 x 8 = 16) fait perdre,
    G n'est pas proposé comme mouvement rentable. Mais s'il tient sa forme récente plus de 10 / 3 = 3,3 matchs
    (4n + 1 x (10 - n) > 20), il est rentable : proposé en pari, avec le nombre de matchs nécessaires."""
    league = _league([], {"type": "auto free agent", "manager": ""})
    out = moves.simulate(_role_result(league, 2), league)
    assert out["bets"] == 1 and len(out["moves"]) == 1
    bet = out["moves"][0]
    assert bet.bet and _names(bet.recv) == ["G"] and _names(bet.give) == ["B"] and bet.my_gain < 0
    assert bet.role_gain_lt < 0 < bet.role_gain_st
    assert bet.role_games_needed == pytest.approx(10 / 3, abs=0.15) and bet.role_games_expected == 10
    rows = moves.rows(out)
    header = rows[moves.HEADER_ROW - 1]
    row = rows[moves.HEADER_ROW]
    assert row[header.index("Statut")] == "pari : rentable s'il tient son rôle récent 3 matchs sur 10"
    assert row[header.index("Matchs nécessaires (niveau st)")] == round(bet.role_games_needed, 1)
    assert any(r and r[0] == "Paris" for r in rows[:moves.HEADER_ROW])
    assert "pari : rentable" in moves.console(out)


def test_free_agent_breakeven_when_already_profitable_or_never():
    """Horizon de 15 jours (10 matchs en st) : G est rentable sur l'horizon court, seuil 3,3 matchs ; H (0,5)
    ne l'est jamais."""
    league = _league(["B"], {"type": "free agent", "manager": ""})
    out = moves.simulate(_role_result(league, 15), league)
    by = {_names(m.recv)[0]: m for m in out["moves"]}
    assert by["G"].my_gain > 0 and not by["G"].bet
    assert by["G"].role_games_needed == pytest.approx(10 / 3, abs=0.15)
    assert by["H"].role_games_needed is None
    rows = moves.rows(out)
    header = rows[moves.HEADER_ROW - 1]
    row = next(r for r in rows[moves.HEADER_ROW:] if r and r[2] == "H")
    assert row[header.index("Matchs nécessaires (niveau st)")] == "jamais"
    assert row[header.index("Statut")] == "pas rentable, même si son rôle récent tient"


# --- Contre-propales ------------------------------------------------------------------------------

def _offer(team1, team2, **conf):
    league = _auto_league()
    league["moves"].update(simulate={"team1": team1, "team2": team2}, **conf)
    return moves.simulate_trade(_auto_result(league), league)


def test_counter_variants_keep_part_of_the_offer_and_its_balance():
    result = _auto_result(_auto_league())
    mine, theirs = result["teams"][0].players, result["teams"][1].players
    one = moves._counter_variants(mine, theirs, mine[:1], theirs[:1])
    a, b = len(mine) - 1, len(theirs) - 1
    assert len(one["plus 1"]) == a * b and len(one["changed"]) == a + b
    assert all(mine[0] in g and theirs[0] in r for k in ("plus 1", "plus 2") for g, r in one[k])
    assert all(mine[0] in g or theirs[0] in r for g, r in one["changed"])
    uneven = moves._counter_variants(mine, theirs, mine[:2], theirs[:1])
    assert all(len(g) - len(r) == 1 for pairs in uneven.values() for g, r in pairs)
    two = moves._counter_variants(mine, theirs, mine[:2], theirs[:2])
    assert all(1 <= len(g) == len(r) <= moves.MAX_PLAYERS for pairs in two.values() for g, r in pairs)
    offer = {id(x) for x in mine[:2] + theirs[:2]}
    assert all(offer & {id(x) for x in g + r} for pairs in two.values() for g, r in pairs)


def test_counter_offers_match_a_direct_simulation_without_duplicates():
    mine, theirs = (AUTO_ROSTERS[m] for m in list(AUTO_ROSTERS)[:2])
    checked = 0
    for give in mine:
        for recv in theirs:
            out = _offer([give], [recv], value_tolerance=1.0)
            assert len(out["counters"]) <= moves.COUNTER_RESULTS
            for m in out["counters"]:
                names = _names(m.give) + _names(m.recv)
                assert len(set(names)) == len(names) and {give, recv} & set(names)
                assert m.my_gain >= out["move"].my_gain + 0.01 - 1e-9
                assert m.partner_loses == (m.partner_gain < -1e-9) and m.p_first is not None
                direct = _offer(_names(m.give), _names(m.recv))["move"]
                assert (m.my_gain, m.partner_gain) == pytest.approx((direct.my_gain, direct.partner_gain))
                checked += 1
            loses = [m.partner_loses for m in out["counters"]]
            assert loses == sorted(loses)
    assert checked


def test_counter_offers_only_for_an_offer_made_to_me():
    league = _sim_league(["C"], ["E"])
    assert moves.simulate_trade(_result(league), league)["counters"] is None
    league = _sim_league(["B"], ["G"])         # joueur libre
    assert moves.simulate_trade(_result(league), league)["counters"] is None


def test_counter_block_is_below_the_offer(monkeypatch):
    league = _sim_league(["B"], ["C"])
    out = moves.simulate_trade(_result(league), league)
    out["counters"] = [out["move"]]
    out["move"].tier, out["move"].partner_loses = "plus 1", True
    rows = moves.simulation_rows(out)
    top = moves.HEADER_ROW
    assert rows[top][0] == 1 and rows[top + 1] == [] and rows[top + 2][0] == moves.COUNTER_TITLE
    assert rows[top + 3] == rows[top - 1] and rows[top + 4][:3] == ["C1", "B", "C"]     # pas un numéro lu par board
    assert rows[top + 4][9] == "offre + 1 joueur de chaque côté, il perd des points"
    out["counters"] = []
    assert moves.simulation_rows(out)[-1][1].startswith("aucune contre-propale")

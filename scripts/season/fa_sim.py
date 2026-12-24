"""Simuler un joueur libre (onglet fa_sim) : ce qu'il m'apporte avec le temps de jeu que je lui suppose.

Réglages de l'onglet settings, section Moves | Free agent sim :
- Player : le joueur libre (dans aucun effectif) ;
- Minutes : temps de jeu supposé par match (vide : sa moyenne des 30 derniers jours) ;
- Until : rôle tenu jusqu'à cette date AAAA-MM-JJ incluse (vide : jusqu'à la fin de saison), puis projection lt ;
- Drop : mon joueur à lâcher (vide : chacun de mes joueurs hors IL est essayé, les 3 meilleurs sont montrés).

Lancé avec Saison > Simuler un mouvement (commande season_simulate), quand Player est renseigné.

Journal des matchs : onglet game_logs (feuilles de match ESPN, rempli par Saison > Projections, voir dvp).

Stats au temps de jeu supposé : stats par minute de ses 30 derniers jours (journal), ramenées vers celles de sa
projection lt (stats lt / minutes lt) avec un poids de SHRINK_MINUTES minutes : 300 minutes récentes valent
autant que la projection ; x minutes supposées. FG% et FT% suivent (réussis et tentés par minute). Les matchs
réels déjà joués à ce temps de jeu (à 3 minutes près ou plus) sont montrés à côté, pour juger si sa production
par minute tient quand son rôle grandit.

Gain roto (même mesure que les mouvements) : le joueur remplace le joueur lâché, mon lineup est réoptimisé.
Pendant la fenêtre (jusqu'à Until), il joue P_ROLE des matchs de son équipe (90 %, il est titulaire de fait)
aux stats du temps de jeu supposé ; ensuite, sa projection lt (matchs attendus des sources). Trois scénarios :
rôle jusqu'à Until, rôle toute la saison, projection lt seule ; et le nombre de matchs au rôle nécessaires
pour gagner au moins Optim | Moves | Min gain (le reste au niveau lt).
"""

import logging
from datetime import date, timedelta

import numpy as np

from scripts.draft.pool import STATS
from scripts.names import name_key
from scripts.season import dvp, moves
from scripts.season.engine import BUCKETS, project_team
from scripts.season.schedule import games_by_team
from scripts.season.tonight import z_params, z_value

log = logging.getLogger("stbl.season.fa_sim")

SHRINK_MINUTES = 300.0
P_ROLE = 0.90
RECENT_DAYS = 30
LAST_GAMES = 10
MINUTES_MARGIN = 3.0
SHOWN_DROPS = 3
BREAKEVEN_STEPS = 7
_I = {s: i for i, s in enumerate(STATS)}
COLUMNS = (("PTS", "pts"), ("REB", "reb"), ("AST", "ast"), ("3PM", "fg3m"), ("STL", "stl"), ("BLK", "blk"),
           ("TO", "tov"))
STATS_HEADER = ["Période", "Matchs", "MIN"] + [label for label, _ in COLUMNS] + ["FG%", "FT%", "Valeur/match (z)"]
GAINS_HEADER = ["Mouvement", "Gain roto (rôle jusqu'à la date)", "Gain si rôle tenu toute la saison",
                "Gain au niveau lt (sans rôle)", "Matchs au rôle nécessaires", "Matchs au rôle d'ici la date",
                "Matchs alignés (fenêtre)", "Verdict"]
LOG_HEADER = ["Date", "Adversaire", "Lieu", "MIN"] + [label for label, _ in COLUMNS] + ["FG", "FT"]


class FaSimError(ValueError):
    pass


def _float(text):
    text = str(text or "").strip().replace(",", ".")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        raise FaSimError(f"Moves | Free agent sim | Minutes = « {text} » : nombre de minutes attendu.") from None


def _date(text):
    text = str(text or "").strip()
    if not text:
        return None
    try:
        if "/" in text:      # date saisie dans Sheets, affichée JJ/MM/AAAA
            d, m, y = (int(v) for v in text.split()[0].split("/"))
            return date(y, m, d)
        return date.fromisoformat(text[:10])
    except ValueError:
        raise FaSimError(f"Moves | Free agent sim | Until = « {text} » : date AAAA-MM-JJ attendue.") from None


def settings_of(league):
    conf = (league.get("moves") or {}).get("fa_sim") or {}
    return {"player": str(conf.get("player") or "").strip(), "minutes": _float(conf.get("minutes")),
            "until": _date(conf.get("until")), "drop": str(conf.get("drop") or "").strip()}


def wanted(league):
    """Un joueur libre est-il saisi (Moves | Free agent sim | Player) ?"""
    return bool(str(((league.get("moves") or {}).get("fa_sim") or {}).get("player") or "").strip())


def player_log(logs, names):
    """Lignes de game_logs d'un joueur (un de ses noms), de la plus ancienne à la plus récente."""
    keys = {name_key(n) for n in names if n}
    return sorted((r for r in logs if name_key(r[5]) in keys), key=lambda r: (r[1], r[0]))


def _totals(rows):
    """(matchs, minutes, totaux dans l'ordre STATS) d'un ensemble de lignes du journal."""
    totals = np.zeros(len(STATS))
    for r in rows:
        values = dict(zip(dvp.STATS, r[8:]))
        for s in STATS:
            totals[_I[s]] += values.get(s, 0.0)
    return len(rows), float(sum(r[7] for r in rows)), totals


def role_per_game(recent, lt_per_game, lt_mpg, minutes):
    """Stats par match au temps de jeu supposé : stats par minute récentes ramenées vers celles de la
    projection lt (poids SHRINK_MINUTES), x minutes."""
    _, played, totals = _totals(recent)
    lt_rate = lt_per_game / lt_mpg if lt_mpg else None
    if played > 0 and lt_rate is not None:
        k = played / (played + SHRINK_MINUTES)
        rate = k * totals / played + (1 - k) * lt_rate
    elif played > 0:
        rate = totals / played
    elif lt_rate is not None:
        rate = lt_rate
    else:
        return None
    return rate * minutes


def _lt_mpg(league, player):
    """Minutes par match de la projection lt (final_projections), ou None."""
    from scripts.db import get_connection

    phases = [(league.get("season") or {}).get("lt_phase") or "lt", "draft"]
    try:
        with get_connection() as conn:
            row = None
            for phase in phases:      # même repli que le chargement des projections lt
                row = row or conn.execute("SELECT mpg, min, gp FROM final_projections WHERE phase=? AND "
                                          "player_id=? ORDER BY season DESC LIMIT 1",
                                          (phase, player.player_id)).fetchone()
    except Exception as exc:      # base absente ou ancienne : stats par minute du journal seules
        log.warning("[Joueur libre] Minutes lt illisibles (%s).", exc)
        return None
    if not row:
        return None
    mpg, total, gp = row
    if mpg:
        return float(mpg)
    return float(total) / float(gp) if total and gp else None


def _line(label, games, minutes, per_game, params, league):
    pct = lambda m, a: "" if not a else round(100 * m / a, 1)
    value = round(z_value(per_game, params, league), 2) if params is not None else ""
    return ([label, games, "" if minutes is None else round(minutes, 1)]
            + [round(float(per_game[_I[key]]), 1) for _, key in COLUMNS]
            + [pct(per_game[_I["fgm"]], per_game[_I["fga"]]), pct(per_game[_I["ftm"]], per_game[_I["fta"]]), value])


def _period(label, rows, params, league):
    games, played, totals = _totals(rows)
    if not games:
        return None
    return _line(label, games, played / games, totals / games, params, league)


def _find_free(sim, name, me):
    """(joueur des projections lt, joueur de mon effectif ou None) ; refusé s'il est chez un autre manager."""
    pl = sim.ctx["lt_pool"].find(name)
    if pl is None:
        raise FaSimError(f"Moves | Free agent sim : « {name} » absent des projections lt.")
    key = name_key(pl.name)
    for i, team in enumerate(sim.teams):
        for x in team.players:
            if key in moves._keys(x):
                if i == me:
                    return pl, x
                raise FaSimError(f"« {pl.name} » est dans l'effectif de {team.manager} : ni libre ni à moi "
                                 "(un échange se simule avec Moves | Team 1 / Team 2).")
    return pl, None


def simulate(result, league, logs, today=None):
    """Stats, journal et gains roto du joueur libre saisi : dictionnaire pour rows()."""
    conf = settings_of(league)
    if not conf["player"]:
        raise FaSimError("Moves | Free agent sim | Player : aucun joueur saisi.")
    sim = moves.Simulator(result, league)
    ctx = sim.ctx
    today = today or ctx["today"]
    me = sim.index(league["draft"].get("my_team"))
    my_team = sim.teams[me]
    pl, mine = _find_free(sim, conf["player"], me)
    st = ctx["st_pool"].find(pl.name) if ctx.get("st_pool") is not None else None
    games_log = player_log(logs, [pl.name, conf["player"]])
    recent = [r for r in games_log if r[1] >= (today - timedelta(days=RECENT_DAYS)).isoformat()]
    lt_mpg = _lt_mpg(league, pl)
    minutes = conf["minutes"]
    if minutes is None:
        n, played, _ = _totals(recent)
        minutes = played / n if n else lt_mpg
    if not minutes:
        raise FaSimError(f"{pl.name} : aucun match récent ni minutes projetées ; renseignez Moves | Free agent "
                         "sim | Minutes.")
    role = role_per_game(recent, pl.per_game, lt_mpg, minutes)
    if role is None:
        raise FaSimError(f"{pl.name} : ni journal de matchs (onglet game_logs) ni minutes projetées.")
    params = z_params(ctx["lt_pool"], league)

    # projection du joueur libre comme un joueur de mon effectif (calendrier, blessure, matchs attendus lt)
    roster = {"players": [moves._fa_entry(pl)], "games": {b: {"remaining": 1e9} for b in BUCKETS}}
    base = project_team("libre", "libre", roster, None, ctx["lt_pool"], ctx["st_pool"], ctx["games"], today,
                        ctx["horizon"], league).players[0]
    start = today
    if base.out_until == "season":
        start = None
    elif base.out_until:
        start = max(today, date.fromisoformat(base.out_until))
    total = float(base.games_sched)
    end = (conf["until"] + timedelta(days=1)) if conf["until"] else None
    window = float(games_by_team(ctx["games"], start, end).get(base.nba_team, 0)) if start else 0.0
    window = min(window, total)
    role_value = z_value(role, params, league)

    keys = {name_key(pl.name)} | (moves._keys(mine) if mine is not None else set())

    def scenario(role_games, lt_games):
        def adjust(team):
            for x in team.players:
                if moves._keys(x) & keys:
                    x.per_game_st = role.copy()
                    x.value_st = role_value
                    x.games_st_expected, x.games_lt_expected = role_games, max(0.0, lt_games)
                    x.games_expected = x.games_st_expected + x.games_lt_expected
        return adjust

    def gain(drop, adjust):
        entries = [moves._entry(x) for x in my_team.players if x is not drop]
        if mine is None:
            entries.append(moves._fa_entry(pl))
        teams, points = sim.evaluate(me, entries, adjust=adjust)
        used = sum(x.games_st_used for x in teams[me].players if moves._keys(x) & keys)
        return float(points.sum(axis=1)[me] - sim.base_total[me]), used

    p_play = base.p_play
    in_window = scenario(window * P_ROLE, (total - window) * p_play)
    if mine is not None:      # déjà dans mon effectif : comparé à sa projection actuelle, personne lâché
        drops = [None]
    elif conf["drop"]:
        drops = [sim.find_on(my_team, conf["drop"])]
    else:
        drops = [x for x in my_team.players if str(x.slot or "").upper() not in moves.IL_SLOTS]
    if not drops:
        raise FaSimError("Aucun joueur à lâcher (hors postes IL) dans mon effectif.")
    tried = sorted(((gain(d, in_window), d) for d in drops), key=lambda t: -t[0][0])[:SHOWN_DROPS]
    min_gain = moves.min_move_gain(league.get("moves") or {})
    results = []
    for (g_window, used), drop in tried:
        g_season = gain(drop, scenario(total * P_ROLE, 0.0))[0]
        g_lt = gain(drop, scenario(0.0, total * p_play))[0]
        needed = None
        if mine is not None:
            pass
        elif g_lt >= min_gain:
            needed = 0.0
        elif g_season >= min_gain:
            lo, hi = 0.0, total * P_ROLE
            for _ in range(BREAKEVEN_STEPS):
                mid = (lo + hi) / 2
                if gain(drop, scenario(mid, (total - mid / P_ROLE) * p_play))[0] >= min_gain:
                    hi = mid
                else:
                    lo = mid
            needed = hi
        results.append({"drop": drop, "window": g_window, "season": g_season, "lt": g_lt, "needed": needed,
                        "used": used})
    stats = [r for r in (
        _period("Saison (matchs joués)", games_log, params, league),
        _period(f"{RECENT_DAYS} derniers jours", recent, params, league),
        _period(f"{LAST_GAMES} derniers matchs", games_log[-LAST_GAMES:], params, league),
        _period(f"Matchs à {minutes - MINUTES_MARGIN:.0f} min ou plus",
                [r for r in games_log if r[7] >= minutes - MINUTES_MARGIN], params, league)) if r]
    stats.append(_line("Projection lt (sources)", "", lt_mpg, pl.per_game, params, league))
    if st is not None:
        stats.append(_line("Projection st (forme récente)", "", None, st.per_game, params, league))
    stats.append(_line(f"Hypothèse : {minutes:.0f} min / match", "", minutes, role, params, league))
    return {"player": pl, "base": base, "minutes": minutes, "until": conf["until"], "today": today,
            "window": window, "role_games": window * P_ROLE, "total": total, "p_play": p_play,
            "stats": stats, "log": games_log[-LAST_GAMES:][::-1], "results": results, "min_gain": min_gain,
            "minutes_given": conf["minutes"] is not None, "lt_mpg": lt_mpg, "mine": mine is not None}


def verdict(r, out):
    if out.get("mine"):
        if r["window"] >= out["min_gain"]:
            return "ce rôle vaut plus que sa projection actuelle : à aligner s'il le tient"
        if r["window"] <= -out["min_gain"]:
            return "ce rôle vaut moins que sa projection actuelle"
        return "ce rôle ne change presque rien à sa projection actuelle"
    if r["window"] >= out["min_gain"]:
        return "signer : rentable avec ce rôle jusqu'à la date"
    if r["needed"] is None:
        return "pas rentable, même avec ce rôle toute la saison"
    if r["needed"] <= 1e-9:
        return "rentable même au niveau lt"
    return (f"rentable s'il tient ce rôle {r['needed']:.0f} matchs "
            f"({out['role_games']:.0f} attendus d'ici la date)")


def _drop_label(r):
    if r["drop"] is None:
        return "personne (déjà dans mon effectif : gains comparés à sa projection actuelle)"
    return f"lâcher {r['drop'].display or r['drop'].name}"


def rows(out):
    """Lignes de l'onglet fa_sim."""
    pl, base = out["player"], out["base"]
    until = out["until"].isoformat() if out["until"] else "la fin de saison"
    hurt = (" ; blessé : absent jusqu'à la fin de saison" if base.out_until == "season"
            else f" ; blessé : retour le {base.out_until}" if base.out_until else "")
    lines = [[f"Simuler un joueur libre - au {out['today'].isoformat()}"],
             ["Joueur", f"{pl.name} ({base.nba_team or pl.team}, {pl.positions}){hurt}"
                        + (" ; déjà dans mon effectif" if out.get("mine") else "")],
             ["Hypothèse", f"{out['minutes']:.0f} min / match"
                           + ("" if out["minutes_given"] else f" (sa moyenne des {RECENT_DAYS} derniers jours)")
                           + f" jusqu'au {until} : {out['window']:.0f} matchs de son équipe, joués à "
                           f"{100 * P_ROLE:.0f} % ; ensuite projection lt ({100 * out['p_play']:.0f} % de ses "
                           f"{out['total'] - out['window']:.0f} matchs restants)"],
             [], ["Stats par match"], STATS_HEADER] + out["stats"]
    lines += [[], ["Effet sur mon équipe (points roto attendus en fin de saison)"], GAINS_HEADER]
    for r in out["results"]:
        needed = ("" if out.get("mine") else "jamais") if r["needed"] is None else round(r["needed"], 1)
        lines.append([_drop_label(r), round(r["window"], 2), round(r["season"], 2),
                      round(r["lt"], 2), needed, round(out["role_games"], 1), round(r["used"], 1), verdict(r, out)])
    lines += [[], [f"{LAST_GAMES} derniers matchs"], LOG_HEADER]
    for r in out["log"]:
        v = dict(zip(dvp.STATS, r[8:]))
        lines.append([r[1], r[3], r[4], r[7]] + [v[key] for _, key in COLUMNS]
                     + [f"{v['fgm']:.0f}-{v['fga']:.0f}", f"{v['ftm']:.0f}-{v['fta']:.0f}"])
    if not out["log"]:
        lines.append(["aucun match dans l'onglet game_logs (rempli par Saison > Projections)"])
    lines += [[], ["Stats à l'hypothèse = stats par minute des 30 derniers jours, ramenées vers la projection lt "
                   f"(poids {SHRINK_MINUTES:.0f} minutes), x minutes supposées ; à comparer aux matchs réels joués "
                   "à ce temps de jeu. Gains = points roto attendus en fin de saison, mon lineup réoptimisé, "
                   "comme les mouvements. Matchs au rôle nécessaires = ses premiers matchs à l'hypothèse (le reste "
                   "au niveau lt) pour gagner au moins Optim | Moves | Min gain ; « jamais » : pas rentable même "
                   "en tenant ce rôle toute la saison."]]
    return lines


def console(out):
    text = [f"Joueur libre : {out['player'].name}, {out['minutes']:.0f} min / match, "
            f"{out['role_games']:.0f} matchs au rôle"]
    for r in out["results"]:
        text.append(f"  {_drop_label(r)} : {r['window']:+.2f} pts (rôle jusqu'à la date), "
                    f"{r['season']:+.2f} (toute la saison), {r['lt']:+.2f} (lt) ; {verdict(r, out)}")
    return "\n".join(text)


def load_logs(book, league):
    gs = league.get("google_sheets") or {}
    return dvp.parse_logs(dvp._read_tab(book, gs.get("game_logs_tab") or "game_logs")) if book is not None else []


"""Bloc « Ce soir » de season_reco : faire jouer ou garder le match de chacun de mes joueurs.

Pour chaque joueur de mon effectif qui a un match ce soir (date de New York) :
- stats projetées du match = phase st par match, ajustées par la défense adverse (onglet dvp) : écart de
  l'adversaire à la moyenne de la ligue, au même lieu (il reçoit / il se déplace), tempéré par le nombre
  de matchs observés (poids n / (n + SHRINK_GAMES)) ; joueur multi-postes : moyenne de ses postes ;
- valeur du match = valeur/match st (somme des z-scores AVG, comme le bloc Mon effectif) + effet de
  l'adversaire (mêmes z-scores, recalculés avec et sans ajustement) ;
- gain du match (points roto) = mes points roto espérés en jouant ce match (stats ajustées) moins en le
  gardant, avec la même mesure que l'optimiseur (engine.roto_scorer) : les plafonds G / F / C / Util étant
  limités, garder ce match permet à un autre joueur coupé par le plafond d'en jouer un de plus plus tard
  (ou, si l'optimiseur ne le faisait pas jouer, le jouer en coûte un à un autre joueur) ; on retient la
  meilleure option possible (changements de poste compris). Le gain sans adversaire redonne le choix de
  l'optimiseur ; la défense adverse ne fait que déplacer la limite ;
- verdict : Jouer si le gain est positif, sinon Garder le match.

Le bloc a une hauteur fixe (BLOCK_ROWS lignes) en haut de l'onglet, pour être toujours au même endroit.
"""

import logging
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import numpy as np

from scripts.draft.pool import STATS
from scripts.season import dvp
from scripts.season.engine import BUCKETS, _Flow, buckets_of

log = logging.getLogger(__name__)

NEW_YORK, PARIS = ZoneInfo("America/New_York"), ZoneInfo("Europe/Paris")
SHRINK_GAMES = 12
BLOCK_ROWS = 22            # titre et note, en-tête, 16 joueurs, information, lignes vides
MAX_PLAYERS = 16
COUNTING = ("pts", "reb", "ast", "fg3m", "stl", "blk", "tov")
LABELS = {"pts": "PTS", "reb": "REB", "ast": "AST", "fg3m": "3PM", "stl": "STL", "blk": "BLK", "tov": "TO",
          "fgp": "FG%", "ftp": "FT%"}
HEADER = (["Joueur", "Postes", "Match", "Heure (Paris)", "Défense adverse"]
          + [LABELS[c] for c in COUNTING] + ["FG%", "FT%"]
          + ["Valeur/match (st)", "Effet adversaire", "Valeur du match", "Match en jeu (plafond)",
             "Gain sans adversaire (pts roto)", "Gain du match (pts roto)", "Verdict"])
GAIN_TOLERANCE = 1e-6
_I = {s: i for i, s in enumerate(STATS)}


def game_day(now=None):
    """Jour des matchs « de ce soir » : date de New York (le matin à Paris, les matchs de la nuit à venir)."""
    return (now or datetime.now(timezone.utc)).astimezone(NEW_YORK).date()


def factors(table, team, venue, positions):
    """Effet de la défense de `team` (lieu `venue`) : {stat: écart relatif ; fgp / ftp : écart en points}."""
    out, used = dict.fromkeys(COUNTING + ("fgp", "ftp"), 0.0), []
    for pos in positions:
        entry, base = table.get((pos, team, venue)), table.get((pos, dvp.AVERAGE, venue))
        if not entry or not base:
            continue
        used.append(entry[0])
        k = entry[0] / (entry[0] + SHRINK_GAMES)
        team_pg, league_pg = dvp.per_game(entry), dvp.per_game(base)
        for c in COUNTING:
            if league_pg[c]:
                out[c] += k * (team_pg[c] / league_pg[c] - 1)
        for c in ("fgp", "ftp"):
            if team_pg[c] is not None and league_pg[c] is not None:
                out[c] += k * (team_pg[c] - league_pg[c])
    if not used:
        return None, 0
    return {c: v / len(used) for c, v in out.items()}, min(used)


def adjusted(per_game, f):
    """Stats par match ajustées (tableau STATS) : comptage x (1 + écart) ; réussite + écart x tentatives."""
    out = per_game.copy()
    for c in COUNTING:
        out[_I[c]] = per_game[_I[c]] * (1 + f[c])
    out[_I["fgm"]] = per_game[_I["fgm"]] + f["fgp"] / 100 * per_game[_I["fga"]]
    out[_I["ftm"]] = per_game[_I["ftm"]] + f["ftp"] / 100 * per_game[_I["fta"]]
    return out


def z_params(pool, league):
    """Paramètres des z-scores AVG de la phase st (même calcul que les projections)."""
    from scripts.weighting.zscores import reference_params

    rows = [dict({s: float(p.per_game[_I[s]]) * p.gp for s in STATS}, gp=p.gp) for p in pool.players if p.gp]
    return reference_params(rows, league)["avg"]


def z_value(per_game, params, league):
    from scripts.weighting.zscores import CATEGORIES, apply_params

    row = dict({s: float(per_game[_I[s]]) for s in STATS}, gp=1.0)
    weights = {c: float(league["categories"].get(c, 0)) for c in CATEGORIES}
    apply_params([row], params, weights, "avg")
    return row["z_sum_avg"]


def _feasible(team, demand):
    """Ces matchs (unité -> matchs) tiennent-ils dans les plafonds G / F / C / Util ?"""
    flow, source, sink = _Flow(), ("source",), ("sink",)
    for bucket in BUCKETS:
        flow.add_edge(("bucket", bucket), sink, max(0.0, float(team.caps.get(bucket, 0.0))))
    total = 0.0
    by_id = {id(p): p for p in team.players}
    for (pid, period), games in demand.items():
        if games <= 1e-9:
            continue
        node = ("unit", pid, period)
        for bucket in dict.fromkeys(buckets_of(by_id[pid].positions) + ["UTIL"]):
            flow.add_edge(node, ("bucket", bucket), games)
        flow.add_edge(source, node, games)
        total += games
    flow.augment(source, sink)
    return sum(flow.flow(source, ("unit", pid, period)) for pid, period in demand) >= total - 1e-6


def alternatives(team, player):
    """Ce que le plafond change ailleurs selon que `player` joue ce soir ou non.

    Retourne (joue, [(autre joueur, signe)]) : joue = l'optimiseur lui donne ce match ; chaque autre joueur
    peut récupérer (+1, si je garde ce match) ou perdre (-1, si je le joue) un match lt sans dépasser les
    plafonds G / F / C / Util (changements de poste compris). Liste vide : le plafond n'est pas limitant.
    """
    demand = {}
    for p in team.players:
        demand[(id(p), 0)] = p.games_st_used
        demand[(id(p), 1)] = p.games_lt_used
    plays = player.games_st_used >= 0.5
    base = dict(demand)
    base[(id(player), 0)] = max(0.0, base[(id(player), 0)] + (-1.0 if plays else 1.0))
    if not plays and _feasible(team, base):
        return plays, []
    sign = 1.0 if plays else -1.0
    out = []
    for other in team.players:
        if not other.found or other.games_lt_expected <= 1e-9:
            continue
        if (plays and other.games_lt_used >= other.games_lt_expected - 1e-6) or \
                (not plays and other.games_lt_used <= 1e-6):
            continue
        trial = dict(base)
        trial[(id(other), 1)] = max(0.0, trial[(id(other), 1)] + sign)
        if _feasible(team, trial):
            out.append((other, sign))
    return plays, out


def gains(team, player, base_game, game, score):
    """(gain avec l'adversaire, gain sans, libellé du match en jeu) en points roto : jouer ce soir contre
    garder le match, le plafond donnant ou reprenant le meilleur match lt possible ailleurs."""
    totals = team.actual + team.remaining
    plays, others = alternatives(team, player)
    if plays:       # garder le match : il sort des totaux, le meilleur joueur coupé le reprend
        kept = totals - base_game
        keep, label = score(kept), "plafond non limitant"
        for other, _ in others:
            value = score(kept + other.per_game_lt)
            if value > keep:
                keep, label = value, f"{other.display or other.name} : 1 match lt récupéré si je garde"
        return score(kept + game) - keep, score(kept + base_game) - keep, label
    now = score(totals)
    if not others:  # plafond libre : le match s'ajoute
        return score(totals + game) - now, score(totals + base_game) - now, "plafond libre"
    best = best0 = None
    for other, _ in others:  # le joueur qui perd le moins à céder un match lt
        with_game = score(totals + game - other.per_game_lt)
        if best is None or with_game > best[0]:
            best = (with_game, other)
        best0 = max(best0 if best0 is not None else -np.inf, score(totals + base_game - other.per_game_lt))
    other = best[1]
    return best[0] - now, best0 - now, f"{other.display or other.name} : 1 match lt perdu si je joue"


def _start(iso):
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(PARIS).strftime("%H:%M")
    except ValueError:
        return ""


def evaluate(team, games_dvp, fixtures_today, pool, league, today, score):
    """Lignes joueur du bloc (dicts) pour mes joueurs qui jouent ce soir ; aussi les absents."""
    table = dvp.defense_table(games_dvp) if games_dvp else {}
    params = z_params(pool, league) if pool is not None else None
    by_team = {}
    for g in fixtures_today:
        by_team[g["home"]] = (g["away"], True, g["start"])
        by_team[g["away"]] = (g["home"], False, g["start"])
    playing, idle, injured = [], [], []
    for p in team.players:
        name = p.display or p.name
        if p.out_until and (p.out_until == "season" or p.out_until > today.isoformat()):
            injured.append(name)
            continue
        if p.nba_team not in by_team:
            idle.append(name)
            continue
        opp, home, start = by_team[p.nba_team]
        line = {"player": p, "name": name, "match": f"vs {opp} (dom.)" if home else f"@ {opp}",
                "start": _start(start), "base": p.value_st if p.value_st is not None else p.value,
                "stats": p.per_game_st, "effect": 0.0, "defense": "DvP indisponible"}
        positions = [b for b in buckets_of(p.positions) if b in dvp.POSITIONS]
        f, n = factors(table, opp, dvp.AWAY if home else dvp.HOME, positions) if table else (None, 0)
        if f is not None and p.found:
            line["stats"] = adjusted(p.per_game_st, f)
            if params is not None:
                line["effect"] = (z_value(line["stats"], params, league)
                                  - z_value(p.per_game_st, params, league))
            parts = sorted(((c, v) for c, v in f.items()), key=lambda cv: -abs(cv[1] * (100 if cv[0] in COUNTING else 10)))
            line["defense"] = f"{opp} {'ext.' if home else 'dom.'}, {n} m. : " + ", ".join(
                f"{LABELS[c]} {v * 100:+.0f} %" if c in COUNTING else f"{LABELS[c]} {v:+.1f} pt" for c, v in parts[:3])
        line["value"] = line["base"] + line["effect"]
        if p.found:
            line["gain"], line["gain0"], line["source"] = gains(team, p, p.per_game_st, line["stats"], score)
            line["verdict"] = "Jouer" if line["gain"] > GAIN_TOLERANCE else "Garder le match"
        else:
            line["gain"] = line["gain0"] = 0.0
            line["source"], line["verdict"] = "sans projection", "sans projection"
        playing.append(line)
    playing.sort(key=lambda l: -l["gain"])
    return playing, idle, injured


def _stats_cells(per_game):
    cells = [round(float(per_game[_I[c]]), 1) for c in COUNTING]
    for made, att in (("fgm", "fga"), ("ftm", "fta")):
        cells.append(round(100 * float(per_game[_I[made]]) / float(per_game[_I[att]]), 1)
                     if per_game[_I[att]] else "")
    return cells


def rows(team, games_dvp, fixtures_today, pool, league, day, score, starters=8):
    """Bloc « Ce soir » de hauteur fixe (BLOCK_ROWS lignes)."""
    title = [f"Ce soir ({team.manager}) : matchs du {day.isoformat()} (date de New York)",
             "gain du match = mes points roto espérés en le jouant (stats ajustées par la défense adverse, onglet "
             f"dvp, même lieu, écart tempéré n / (n + {SHRINK_GAMES}) matchs) moins en le gardant (le plafond "
             "donne alors ce match à un autre joueur plus tard) : même mesure que l'optimiseur ; Jouer si gain > 0. "
             "Valeur (z-scores) à titre indicatif"]
    out = [title]
    if fixtures_today is None:
        out.append(["Programme du soir indisponible (ESPN) : bloc non calculé."])
    else:
        playing, idle, injured = evaluate(team, games_dvp, fixtures_today, pool, league, day, score)
        out.append(HEADER)
        for l in playing[:MAX_PLAYERS]:
            out.append([l["name"], l["player"].positions, l["match"], l["start"], l["defense"]]
                       + _stats_cells(l["stats"])
                       + [round(l["base"], 2), round(l["effect"], 2), round(l["value"], 2), l["source"],
                          round(l["gain0"], 4), round(l["gain"], 4), l["verdict"]])
        if not playing:
            out.append(["Aucun de mes joueurs ne joue ce soir."])
        go = sum(l["verdict"] == "Jouer" for l in playing)
        info = f"Sans match : {', '.join(idle) or '-'} ; blessés : {', '.join(injured) or '-'}"
        if go > starters:
            info += f" ; attention : {go} joueurs à faire jouer pour {starters} places de titulaire"
        out.append([info])
    out = out[:BLOCK_ROWS - 1]
    return out + [[] for _ in range(BLOCK_ROWS - len(out))]


def placeholder(message):
    """Bloc de même hauteur quand le calcul n'est pas possible (la mise en page ne bouge pas)."""
    out = [["Ce soir", message]]
    return out + [[] for _ in range(BLOCK_ROWS - 1)]


def block(result, games_dvp, league, http=None, now=None):
    """Bloc « Ce soir » de mon équipe (toujours BLOCK_ROWS lignes)."""
    team = next((t for t in result["teams"] if t.manager == result["my_team"]), None)
    if team is None:
        return placeholder("mon équipe est introuvable dans les effectifs.")
    day = game_day(now)
    fixtures_today = dvp.fixtures(day, http)
    if fixtures_today is None:
        log.warning("[Ce soir] Programme ESPN du %s indisponible.", day.isoformat())
    pool = (result.get("context") or {}).get("st_pool") or (result.get("context") or {}).get("lt_pool")
    roster = league.get("roster") or {}
    starters = sum(int(v) for k, v in roster.items() if k not in ("BN", "IL")) or 8
    from scripts.season.engine import roto_scorer

    try:
        opponents = [t for t in result["teams"] if t is not team]
        score = roto_scorer(opponents, result["categories"], result["weights"])
        return rows(team, games_dvp, fixtures_today, pool, league, day, score, starters)
    except Exception as exc:      # jamais bloquant pour les projections
        log.warning("[Ce soir] Bloc non calculé (%s).", exc)
        return placeholder(f"bloc non calculé ({exc}).")

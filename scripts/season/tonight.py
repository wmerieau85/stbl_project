"""Bloc « Ce soir » de season_reco : faire jouer ou garder le match de chacun de mes joueurs.

Pour chaque joueur de mon effectif qui a un match ce soir (date de New York) :
- stats projetées du match = phase st par match, ajustées par la défense adverse (onglet dvp) : écart de
  l'adversaire à la moyenne de la ligue, au même lieu (il reçoit / il se déplace), tempéré par le nombre
  de matchs observés (poids n / (n + SHRINK_GAMES)) ; joueur multi-postes : moyenne de ses postes ;
- valeur du match = valeur/match st (somme des z-scores AVG, comme le bloc Mon effectif) + effet de
  l'adversaire (mêmes z-scores, recalculés avec et sans ajustement) ;
- seuil = valeur du match que le plafond de matchs fait gagner ou perdre ailleurs : les plafonds G / F /
  C / Util étant limités, jouer ce soir consomme un match qu'un autre joueur aurait joué plus tard.
  On cherche d'abord parmi les joueurs à la limite des plafonds (une partie seulement de leurs matchs lt
  affectés), puis parmi les autres ; si le plafond n'est pas limitant, le seuil est 0 ;
- verdict : Jouer si la valeur du match dépasse le seuil, sinon Garder le match.

Le bloc a une hauteur fixe (BLOCK_ROWS lignes) en haut de l'onglet, pour être toujours au même endroit.
"""

import logging
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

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
          + ["Valeur/match (st)", "Effet adversaire", "Valeur du match", "Seuil (plafond)", "Match en jeu",
             "Écart", "Verdict"])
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


def threshold(team, player):
    """(seuil, libellé) : valeur du match lt gagné ailleurs si `player` ne joue pas ce soir, ou perdu s'il
    joue ; (0, plafond non limitant) si aucun autre match n'est en jeu."""
    demand = {}
    for p in team.players:
        demand[(id(p), 0)] = p.games_st_used
        demand[(id(p), 1)] = p.games_lt_used
    key = (id(player), 0)
    plays = player.games_st_used >= 0.5
    base = dict(demand)
    base[key] = max(0.0, base[key] + (-1.0 if plays else 1.0))
    if not plays and _feasible(team, base):
        return 0.0, "plafond libre"
    lt = [p for p in team.players if p.found and p.games_lt_expected > 1e-9]
    margin = [p for p in lt if 1e-6 < p.games_lt_used < p.games_lt_expected - 1e-6]
    if plays:      # match libéré : le meilleur match lt coupé par le plafond qui peut le reprendre
        groups = (sorted(margin, key=lambda p: -p.value),
                  sorted((p for p in lt if p.games_lt_used < p.games_lt_expected - 1e-6), key=lambda p: -p.value))
        sign, verb = 1.0, "récupéré"
    else:          # match ajouté : le moins bon match lt affecté qui peut lui laisser la place
        groups = (sorted(margin, key=lambda p: p.value),
                  sorted((p for p in lt if p.games_lt_used > 1e-6), key=lambda p: p.value))
        sign, verb = -1.0, "perdu"
    for group in groups:
        for other in group:
            trial = dict(base)
            trial[(id(other), 1)] = max(0.0, trial[(id(other), 1)] + sign)
            if _feasible(team, trial):
                return other.value, f"{other.display or other.name} : 1 match lt {verb}"
    return 0.0, "plafond non limitant"


def _start(iso):
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(PARIS).strftime("%H:%M")
    except ValueError:
        return ""


def evaluate(team, games_dvp, fixtures_today, pool, league, today):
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
        line["threshold"], line["source"] = threshold(team, p) if p.found else (0.0, "sans projection")
        line["verdict"] = ("Jouer" if line["value"] > line["threshold"] else "Garder le match") if p.found \
            else "sans projection"
        playing.append(line)
    playing.sort(key=lambda l: -(l["value"] - l["threshold"]))
    return playing, idle, injured


def _stats_cells(per_game):
    cells = [round(float(per_game[_I[c]]), 1) for c in COUNTING]
    for made, att in (("fgm", "fga"), ("ftm", "fta")):
        cells.append(round(100 * float(per_game[_I[made]]) / float(per_game[_I[att]]), 1)
                     if per_game[_I[att]] else "")
    return cells


def rows(team, games_dvp, fixtures_today, pool, league, day, starters=8):
    """Bloc « Ce soir » de hauteur fixe (BLOCK_ROWS lignes)."""
    title = [f"Ce soir ({team.manager}) : matchs du {day.isoformat()} (date de New York)",
             "valeur du match = valeur/match st + effet de la défense adverse (onglet dvp, même lieu, écart "
             f"tempéré : n / (n + {SHRINK_GAMES}) matchs) ; seuil = valeur du match lt que le plafond fait gagner "
             "(si je garde ce match) ou perdre (si je le joue) ailleurs ; Jouer si valeur > seuil"]
    out = [title]
    if fixtures_today is None:
        out.append(["Programme du soir indisponible (ESPN) : bloc non calculé."])
    else:
        playing, idle, injured = evaluate(team, games_dvp, fixtures_today, pool, league, day)
        out.append(HEADER)
        for l in playing[:MAX_PLAYERS]:
            out.append([l["name"], l["player"].positions, l["match"], l["start"], l["defense"]]
                       + _stats_cells(l["stats"])
                       + [round(l["base"], 2), round(l["effect"], 2), round(l["value"], 2),
                          round(l["threshold"], 2), l["source"], round(l["value"] - l["threshold"], 2),
                          l["verdict"]])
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
    try:
        return rows(team, games_dvp, fixtures_today, pool, league, day, starters)
    except Exception as exc:      # jamais bloquant pour les projections
        log.warning("[Ce soir] Bloc non calculé (%s).", exc)
        return placeholder(f"bloc non calculé ({exc}).")

"""Défense contre chaque poste (FantasyPros « NBA Defense vs. Position ») : onglet dvp.

Pour chaque poste (PG, SG, SF, PF, C), statistiques concédées par match par chaque équipe aux joueurs de ce
poste, depuis le début de la saison : PTS, REB, AST, 3PM, STL, BLK, TO, FG%, FT%. Une ligne « Moyenne ligue »
par poste sert de référence (un écart à la moyenne = match plus ou moins favorable).

La page ne publie pas de tableau HTML : les données sont dans le JSON `window.FP.reportConfig`
(table.rows : une ligne par équipe). Une adresse par poste :
    https://www.fantasypros.com/nba/defense-vs-position.php?position=SG&year=2026
"""

import json
import logging
from datetime import date

log = logging.getLogger("stbl.season.dvp")

URL = "https://www.fantasypros.com/nba/defense-vs-position.php?position={position}&year={year}"
POSITIONS = ("PG", "SG", "SF", "PF", "C")
# clé FantasyPros -> (clé interne, libellé de l'onglet)
FIELDS = (("points", "pts", "PTS"), ("rebounds", "reb", "REB"), ("assists", "ast", "AST"),
          ("three_points_made", "fg3m", "3PM"), ("steals", "stl", "STL"), ("blocks", "blk", "BLK"),
          ("turnovers", "tov", "TO"), ("field_goals_perc", "fgp", "FG%"), ("free_throw_perc", "ftp", "FT%"))
HEADER = ["Poste", "Équipe", "Nom"] + [label for _, _, label in FIELDS] + ["Lu le"]
MARKER = "window.FP.reportConfig ="
AVERAGE = "Moyenne ligue"


class DvpError(RuntimeError):
    pass


def season_year(season):
    """« 2026-27 » -> 2026 (année du filtre de la page)."""
    return int(str(season)[:4])


def parse(html):
    """HTML d'une page -> [{team, name, pts, reb, ast, fg3m, stl, blk, tov, fgp, ftp}] (FG% / FT% en %)."""
    start = (html or "").find(MARKER)
    if start < 0:
        raise DvpError("données absentes de la page (window.FP.reportConfig introuvable)")
    try:
        config, _ = json.JSONDecoder().raw_decode(html[start + len(MARKER):].lstrip())
    except ValueError as exc:
        raise DvpError(f"JSON illisible ({exc})") from exc
    out = []
    for row in (config.get("table") or {}).get("rows") or []:
        team = row.get("team") or {}
        entry = {"team": str(team.get("id") or row.get("id") or "").upper(), "name": team.get("name", "")}
        for key, name, _ in FIELDS:
            value = row.get(key)
            entry[name] = float(value) if isinstance(value, (int, float)) else None
        if entry["team"]:
            out.append(entry)
    if not out:
        raise DvpError("tableau vide")
    return out


def fetch(season, http=None, positions=POSITIONS):
    """{poste: lignes} ; un poste en échec est signalé et omis."""
    if http is None:
        from scripts.http_client import HttpClient
        http = HttpClient()
    data = {}
    for position in positions:
        url = URL.format(position=position, year=season_year(season))
        html = http.get_text(url)
        if html is None:
            log.warning("[DvP] %s : page indisponible.", position)
            continue
        try:
            data[position] = parse(html)
        except DvpError as exc:
            log.warning("[DvP] %s : %s.", position, exc)
    return data


def rows(data, today=None):
    """Lignes de l'onglet dvp : par poste, la moyenne de la ligue puis les équipes (ordre alphabétique)."""
    stamp = (today or date.today()).isoformat()
    out = [HEADER]
    for position in POSITIONS:
        teams = data.get(position)
        if not teams:
            continue
        avg = []
        for _, name, _ in FIELDS:
            values = [t[name] for t in teams if t[name] is not None]
            avg.append(round(sum(values) / len(values), 2) if values else "")
        out.append([position, "", AVERAGE] + avg + [stamp])
        for t in sorted(teams, key=lambda x: x["team"]):
            out.append([position, t["team"], t["name"]] + ["" if t[n] is None else t[n] for _, n, _ in FIELDS]
                       + [stamp])
    return out


def update(book, league, settings, http=None):
    """Lit les 5 postes et écrit l'onglet dvp ; renvoie le nombre de postes lus (0 : onglet inchangé)."""
    data = fetch(settings["active_season"], http)
    if not data:
        log.warning("[DvP] Aucun poste lu : onglet dvp inchangé.")
        return 0
    from scripts.sheets import write_tab
    tab = (league.get("google_sheets") or {}).get("dvp_tab") or "dvp"
    write_tab(book, tab, rows(data))
    log.info("[DvP] Onglet %s mis à jour : %d postes x %d équipes.", tab, len(data),
             max(len(v) for v in data.values()))
    return len(data)

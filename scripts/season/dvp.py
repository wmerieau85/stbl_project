"""Défense contre chaque poste (DvP), calculée depuis les feuilles de match ESPN : onglets dvp et dvp_games.

Pour chaque match terminé de la saison régulière, les stats de chaque joueur (poste ESPN G / F / C) sont
additionnées par poste et portées au débit de l'équipe adverse : « ce que l'équipe X a concédé aux G ce
soir-là ». Ces agrégats sont gardés dans l'onglet dvp_games (une ligne par match, équipe qui défend et
poste), ce qui évite de tout relire : chaque lancement ne télécharge que les nouveaux matchs.

L'onglet dvp en tire, par poste et par équipe, les stats concédées par match (PTS, REB, AST, 3PM, STL, BLK,
TO ; FG% et FT% = total réussis / total tentés) : saison entière, puis l'équipe à domicile et à l'extérieur,
avec une ligne « Moyenne ligue » par poste comme référence.

Sources (sans clé, joignables depuis GitHub Actions) :
    https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates=AAAAMMJJ   (matchs du jour)
    https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary?event=ID          (feuille de match)
"""

import json
import logging
from collections import defaultdict
from datetime import date, timedelta

from scripts.season.schedule import team_code

log = logging.getLogger("stbl.season.dvp")

SCOREBOARD_URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates={day}"
SUMMARY_URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary?event={event}"
POSITIONS = ("G", "F", "C")
REGULAR_SEASON = 2
STATS = ("pts", "reb", "ast", "fg3m", "stl", "blk", "tov", "fgm", "fga", "ftm", "fta")
# libellé ESPN -> stats internes (« 14-21 » = réussis-tentés)
ESPN_LABELS = {"PTS": ("pts",), "REB": ("reb",), "AST": ("ast",), "STL": ("stl",), "BLK": ("blk",),
               "TO": ("tov",), "FG": ("fgm", "fga"), "3PT": ("fg3m", None), "FT": ("ftm", "fta")}
GAMES_HEADER = ["Match", "Date", "Équipe", "Adversaire", "Lieu", "Poste"] + list(STATS)
HOME, AWAY, ALL = "Dom", "Ext", "Tous"
COLUMNS = (("PTS", "pts"), ("REB", "reb"), ("AST", "ast"), ("3PM", "fg3m"), ("STL", "stl"), ("BLK", "blk"),
           ("TO", "tov"))
HEADER = ["Poste", "Équipe", "Lieu", "Matchs"] + [label for label, _ in COLUMNS] + ["FG%", "FT%", "Lu le"]
AVERAGE = "Moyenne ligue"
RECHECK_DAYS = 2          # derniers jours déjà lus, relus (matchs encore en cours au lancement précédent)


def season_start(season):
    """Premier jour examiné : 15 octobre de la première année (la présaison est écartée par ESPN)."""
    return date(int(str(season)[:4]), 10, 15)


def position(code):
    """Poste ESPN (G, PG, SG, F, SF, PF, C, G-F...) -> G / F / C, ou None."""
    code = (code or "").strip().upper()
    if code[:1] in ("G", "F", "C"):
        return code[:1]
    return {"PG": "G", "SG": "G", "SF": "F", "PF": "F"}.get(code[:2])


def _number(text):
    try:
        return float(text)
    except (TypeError, ValueError):
        return 0.0


def scoreboard_events(data):
    """Scoreboard ESPN -> ids des matchs terminés de saison régulière."""
    out = []
    for event in (data or {}).get("events") or []:
        season_type = ((event.get("season") or {}).get("type"))
        completed = (((event.get("status") or {}).get("type") or {}).get("completed"))
        if completed and season_type in (None, REGULAR_SEASON):
            out.append(str(event["id"]))
    return out


def game_rows(event, day, data):
    """Feuille de match ESPN -> lignes de dvp_games (équipe qui défend, poste, stats concédées)."""
    venues = {}
    for team in ((data.get("header") or {}).get("competitions") or [{}])[0].get("competitors") or []:
        venues[team_code((team.get("team") or {}).get("abbreviation"))] = team.get("homeAway")
    blocks = (data.get("boxscore") or {}).get("players") or []
    teams = [team_code((b.get("team") or {}).get("abbreviation")) for b in blocks]
    if len(blocks) != 2 or set(teams) != set(venues):
        raise ValueError("feuille de match incomplète")
    out = []
    for i, block in enumerate(blocks):
        defense = teams[1 - i]
        totals = {p: dict.fromkeys(STATS, 0.0) for p in POSITIONS}
        for table in block.get("statistics") or []:
            labels = table.get("labels") or table.get("names") or []
            for athlete in table.get("athletes") or []:
                pos = position(((athlete.get("athlete") or {}).get("position") or {}).get("abbreviation"))
                stats = athlete.get("stats") or []
                if pos is None or athlete.get("didNotPlay") or len(stats) != len(labels):
                    continue
                for label, value in zip(labels, stats):
                    keys = ESPN_LABELS.get(label)
                    if not keys:
                        continue
                    parts = str(value).split("-") if len(keys) == 2 else [value]
                    for key, part in zip(keys, parts):
                        if key:
                            totals[pos][key] += _number(part)
        venue = HOME if venues[defense] == "home" else AWAY
        for pos in POSITIONS:
            out.append([event, day, defense, teams[i], venue, pos] + [totals[pos][s] for s in STATS])
    return out


def _json(http, url):
    text = http.get_text(url)
    if text is None:
        return None
    try:
        return json.loads(text)
    except ValueError:
        log.warning("[DvP] Réponse ESPN illisible : %s", url)
        return None


def days_to_read(stored, start, today):
    """Jours à (re)lire : ceux sans match connu, plus les RECHECK_DAYS derniers jours déjà lus."""
    known = sorted({row[1] for row in stored})
    recent = set(known[-RECHECK_DAYS:])
    out, day = [], start
    while day <= today:
        iso = day.isoformat()
        if iso not in known or iso in recent:
            out.append(iso)
        day += timedelta(days=1)
    return out


def fetch(stored, season, today, http=None):
    """Lignes de dvp_games complétées par les matchs terminés pas encore lus ; (lignes, nouveaux matchs)."""
    if http is None:
        from scripts.http_client import HttpClient
        http = HttpClient(pause_seconds=0.2)
    rows = [list(r) for r in stored]
    seen = {r[0] for r in rows}
    added = failed = 0
    for iso in days_to_read(rows, season_start(season), today):
        board = _json(http, SCOREBOARD_URL.format(day=iso.replace("-", "")))
        if board is None:
            failed += 1
            continue
        for event in scoreboard_events(board):
            if event in seen:
                continue
            summary = _json(http, SUMMARY_URL.format(event=event))
            try:
                if summary is None:
                    raise ValueError("feuille de match indisponible")
                rows += game_rows(event, iso, summary)
            except (ValueError, KeyError, IndexError) as exc:
                log.warning("[DvP] Match %s du %s : %s.", event, iso, exc)
                failed += 1
                continue
            seen.add(event)
            added += 1
    if failed:
        log.warning("[DvP] %d lecture(s) ESPN en échec : reprises au prochain lancement.", failed)
    rows.sort(key=lambda r: (r[1], r[0], r[2], POSITIONS.index(r[5])))
    return rows, added


def parse_stored(values):
    """Contenu de l'onglet dvp_games -> lignes (en-tête et lignes illisibles écartées)."""
    out = []
    for row in values or []:
        if len(row) < len(GAMES_HEADER) or row[0] in ("", GAMES_HEADER[0]) or row[5] not in POSITIONS:
            continue
        out.append([str(row[0]), str(row[1]), row[2], row[3], row[4], row[5]]
                   + [_number(str(v).replace(",", ".")) for v in row[6:len(GAMES_HEADER)]])
    return out


def defense_table(games):
    """{(poste, équipe ou AVERAGE, lieu Tous / Dom / Ext): (matchs, {stat: total})} depuis dvp_games."""
    totals = defaultdict(lambda: dict.fromkeys(STATS, 0.0))
    played = defaultdict(set)
    for row in games:
        event, team, venue, pos = row[0], row[2], row[4], row[5]
        for key in ((pos, team, venue), (pos, team, ALL), (pos, AVERAGE, venue), (pos, AVERAGE, ALL)):
            played[key].add((event, team))
            for name, value in zip(STATS, row[6:]):
                totals[key][name] += value
    return {key: (len(played[key]), totals[key]) for key in played}


def per_game(entry):
    """(matchs, totaux) -> concédé par match : 7 stats de comptage + fgp / ftp en %."""
    games, totals = entry
    out = {key: totals[key] / games for _, key in COLUMNS}
    out["fgp"] = 100 * totals["fgm"] / totals["fga"] if totals["fga"] else None
    out["ftp"] = 100 * totals["ftm"] / totals["fta"] if totals["fta"] else None
    return out


def _line(entry):
    games, values = entry[0], per_game(entry)
    return ([games] + [round(values[key], 2) for _, key in COLUMNS]
            + ["" if values[k] is None else round(values[k], 1) for k in ("fgp", "ftp")])


def rows(games, today=None):
    """Onglet dvp : par poste, moyenne de la ligue puis chaque équipe ; saison, à domicile, à l'extérieur."""
    stamp = (today or date.today()).isoformat()
    table = defense_table(games)
    out = [HEADER]
    teams = sorted({row[2] for row in games})
    for pos in POSITIONS:
        for team in [AVERAGE] + teams:
            for venue in (ALL, HOME, AWAY):
                entry = table.get((pos, team, venue))
                if entry:
                    out.append([pos, team, venue] + _line(entry) + [stamp])
    return out


def fixtures(day, http=None):
    """Matchs NBA d'un jour (date américaine) : [{"home", "away", "start" (UTC ISO)}] ; None si ESPN échoue."""
    if http is None:
        from scripts.http_client import HttpClient
        http = HttpClient(pause_seconds=0.2)
    board = _json(http, SCOREBOARD_URL.format(day=day.strftime("%Y%m%d")))
    if board is None:
        return None
    out = []
    for event in board.get("events") or []:
        teams = {}
        for c in ((event.get("competitions") or [{}])[0].get("competitors") or []):
            teams[c.get("homeAway")] = team_code((c.get("team") or {}).get("abbreviation"))
        if teams.get("home") and teams.get("away"):
            out.append({"home": teams["home"], "away": teams["away"], "start": event.get("date", "")})
    return out


def _read_tab(book, tab):
    import gspread

    try:
        return book.worksheet(tab).get_all_values()
    except gspread.WorksheetNotFound:
        return []


def update(book, league, settings, http=None, today=None):
    """Complète dvp_games et réécrit dvp ; renvoie les lignes de dvp_games ([] : onglets inchangés)."""
    from scripts.sheets import write_tab

    gs = league.get("google_sheets") or {}
    tab, games_tab = gs.get("dvp_tab") or "dvp", gs.get("dvp_games_tab") or "dvp_games"
    today = today or date.today()
    stored = parse_stored(_read_tab(book, games_tab))
    games, added = fetch(stored, settings["active_season"], today, http)
    if not games:
        log.warning("[DvP] Aucun match lu sur ESPN : onglets %s / %s inchangés.", tab, games_tab)
        return []
    if added or not stored:
        write_tab(book, games_tab, [GAMES_HEADER] + games, style=True)
    write_tab(book, tab, rows(games, today), style=True)
    count = len({r[0] for r in games})
    log.info("[DvP] Onglet %s mis à jour : %d matchs (%d nouveaux), postes %s.", tab, count, added,
             " / ".join(POSITIONS))
    return games

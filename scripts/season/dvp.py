"""Défense contre chaque poste (DvP), calculée depuis les feuilles de match ESPN : onglets dvp et dvp_games.

Pour chaque match terminé de la saison régulière, les stats de chaque joueur (poste ESPN G / F / C) sont
additionnées par poste et portées au débit de l'équipe adverse : « ce que l'équipe X a concédé aux G ce
soir-là ». Ces agrégats sont gardés dans l'onglet dvp_games (une ligne par match, équipe qui défend et
poste), ce qui évite de tout relire : chaque lancement ne télécharge que les nouveaux matchs.

L'onglet dvp en tire, par poste et par équipe, les stats concédées par match (PTS, REB, AST, 3PM, STL, BLK,
TO ; FG% et FT% = total réussis / total tentés) : saison entière, puis l'équipe à domicile et à l'extérieur,
avec une ligne « Moyenne ligue » par poste comme référence.

Les mêmes feuilles de match remplissent aussi l'onglet game_logs : une ligne par joueur et par match
(minutes et stats), pour le journal des matchs d'un joueur (Simuler un joueur libre, voir fa_sim).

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
LOGS_HEADER = ["Match", "Date", "Équipe", "Adversaire", "Lieu", "Joueur", "Poste", "min"] + list(STATS)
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


def _blocks(data):
    """Feuille de match ESPN -> (lieux {équipe: home / away}, blocs joueurs, équipes des blocs)."""
    venues = {}
    for team in ((data.get("header") or {}).get("competitions") or [{}])[0].get("competitors") or []:
        venues[team_code((team.get("team") or {}).get("abbreviation"))] = team.get("homeAway")
    blocks = (data.get("boxscore") or {}).get("players") or []
    teams = [team_code((b.get("team") or {}).get("abbreviation")) for b in blocks]
    if len(blocks) != 2 or set(teams) != set(venues):
        raise ValueError("feuille de match incomplète")
    return venues, blocks, teams


def _athletes(block):
    """Joueurs d'un bloc ayant joué : (nom, poste G / F / C ou None, minutes, {stat: valeur})."""
    for table in block.get("statistics") or []:
        labels = table.get("labels") or table.get("names") or []
        for athlete in table.get("athletes") or []:
            info = athlete.get("athlete") or {}
            stats = athlete.get("stats") or []
            if athlete.get("didNotPlay") or len(stats) != len(labels):
                continue
            values, minutes = dict.fromkeys(STATS, 0.0), 0.0
            for label, value in zip(labels, stats):
                if label == "MIN":
                    minutes = _number(value)
                keys = ESPN_LABELS.get(label)
                if not keys:
                    continue
                parts = str(value).split("-") if len(keys) == 2 else [value]
                for key, part in zip(keys, parts):
                    if key:
                        values[key] += _number(part)
            yield (info.get("displayName") or "", position((info.get("position") or {}).get("abbreviation")),
                   minutes, values)


def game_rows(event, day, data):
    """Feuille de match ESPN -> lignes de dvp_games (équipe qui défend, poste, stats concédées)."""
    venues, blocks, teams = _blocks(data)
    out = []
    for i, block in enumerate(blocks):
        defense = teams[1 - i]
        totals = {p: dict.fromkeys(STATS, 0.0) for p in POSITIONS}
        for _, pos, _, values in _athletes(block):
            if pos is None:
                continue
            for key in STATS:
                totals[pos][key] += values[key]
        venue = HOME if venues[defense] == "home" else AWAY
        for pos in POSITIONS:
            out.append([event, day, defense, teams[i], venue, pos] + [totals[pos][s] for s in STATS])
    return out


def player_rows(event, day, data):
    """Feuille de match ESPN -> lignes de game_logs (un joueur ayant joué par ligne)."""
    venues, blocks, teams = _blocks(data)
    out = []
    for i, block in enumerate(blocks):
        venue = HOME if venues[teams[i]] == "home" else AWAY
        for name, pos, minutes, values in _athletes(block):
            if name:
                out.append([event, day, teams[i], teams[1 - i], venue, name, pos or "", minutes]
                           + [values[s] for s in STATS])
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


def fetch(stored, season, today, http=None, logs=None):
    """Lignes de dvp_games complétées par les matchs terminés pas encore lus ; (lignes, nouveaux matchs).

    logs (lignes de game_logs) : complétées aussi, matchs manquants relus même s'ils sont déjà dans
    dvp_games ; retourne alors (lignes, nouveaux matchs, lignes de game_logs, nouveaux matchs du journal)."""
    if http is None:
        from scripts.http_client import HttpClient
        http = HttpClient(pause_seconds=0.2)
    rows = [list(r) for r in stored]
    seen = {r[0] for r in rows}
    log_rows = [list(r) for r in logs] if logs is not None else None
    seen_logs = {r[0] for r in log_rows} if log_rows is not None else set()
    added = added_logs = failed = 0
    for iso in days_to_read(log_rows if log_rows is not None else rows, season_start(season), today):
        board = _json(http, SCOREBOARD_URL.format(day=iso.replace("-", "")))
        if board is None:
            failed += 1
            continue
        for event in scoreboard_events(board):
            need = event not in seen
            need_log = log_rows is not None and event not in seen_logs
            if not need and not need_log:
                continue
            summary = _json(http, SUMMARY_URL.format(event=event))
            try:
                if summary is None:
                    raise ValueError("feuille de match indisponible")
                new = game_rows(event, iso, summary) if need else []
                new_logs = player_rows(event, iso, summary) if need_log else []
            except (ValueError, KeyError, IndexError) as exc:
                log.warning("[DvP] Match %s du %s : %s.", event, iso, exc)
                failed += 1
                continue
            if need:
                rows += new
                seen.add(event)
                added += 1
            if need_log:
                log_rows += new_logs
                seen_logs.add(event)
                added_logs += 1
    if failed:
        log.warning("[DvP] %d lecture(s) ESPN en échec : reprises au prochain lancement.", failed)
    rows.sort(key=lambda r: (r[1], r[0], r[2], POSITIONS.index(r[5])))
    if log_rows is None:
        return rows, added
    log_rows.sort(key=lambda r: (r[1], r[0], r[2], r[5]))
    return rows, added, log_rows, added_logs


def parse_stored(values):
    """Contenu de l'onglet dvp_games -> lignes (en-tête et lignes illisibles écartées)."""
    out = []
    for row in values or []:
        if len(row) < len(GAMES_HEADER) or row[0] in ("", GAMES_HEADER[0]) or row[5] not in POSITIONS:
            continue
        out.append([str(row[0]), str(row[1]), row[2], row[3], row[4], row[5]]
                   + [_number(str(v).replace(",", ".")) for v in row[6:len(GAMES_HEADER)]])
    return out


def parse_logs(values):
    """Contenu de l'onglet game_logs -> lignes (en-tête et lignes illisibles écartées)."""
    out = []
    for row in values or []:
        if len(row) < len(LOGS_HEADER) or row[0] in ("", LOGS_HEADER[0]) or not row[5]:
            continue
        out.append([str(row[0]), str(row[1]), row[2], row[3], row[4], row[5], row[6]]
                   + [_number(str(v).replace(",", ".")) for v in row[7:len(LOGS_HEADER)]])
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
    logs_tab = gs.get("game_logs_tab") or "game_logs"
    today = today or date.today()
    stored = parse_stored(_read_tab(book, games_tab))
    stored_logs = parse_logs(_read_tab(book, logs_tab))
    games, added, logs, added_logs = fetch(stored, settings["active_season"], today, http, logs=stored_logs)
    if not games:
        log.warning("[DvP] Aucun match lu sur ESPN : onglets %s / %s inchangés.", tab, games_tab)
        return []
    if added or not stored:
        write_tab(book, games_tab, [GAMES_HEADER] + games, style=True)
    if logs and (added_logs or not stored_logs):
        write_tab(book, logs_tab, [LOGS_HEADER] + logs)
        log.info("[DvP] Onglet %s : %d lignes joueur (%d matchs, %d nouveaux).", logs_tab, len(logs),
                 len({r[0] for r in logs}), added_logs)
    write_tab(book, tab, rows(games, today), style=True)
    count = len({r[0] for r in games})
    log.info("[DvP] Onglet %s mis à jour : %d matchs (%d nouveaux), postes %s.", tab, count, added,
             " / ".join(POSITIONS))
    return games

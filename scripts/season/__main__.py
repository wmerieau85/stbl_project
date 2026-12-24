"""Module saison : classement réel et projeté en fin de saison.

    python -m scripts.season update             # lit Yahoo, projette, écrit l'onglet season_reco (+ CSV)
    python -m scripts.season update --no-sheet  # console + CSV seulement
    python -m scripts.season update --rosters sheet   # effectifs de l'onglet bdd (Team Season, sinon Team Draft)
    python -m scripts.season moves              # échanges / joueurs libres (lignes Moves | ... de settings) :
                                                # onglet moves_reco (+ CSV) ; Moves | Compare = auto :
                                                # recherche d'échanges gagnant-gagnant sans joueur saisi

Avec le classeur, update écrit aussi les onglets dvp et dvp_games (défense contre chaque poste, feuilles de
match ESPN : voir dvp.py) et le bloc « Ce soir » en haut de season_reco (voir tonight.py).

Données : pages publiques de la ligue Yahoo (effectifs, compteur de matchs par poste, classement),
calendrier NBA, projections lt (reste de la saison) et st (forme récente, 15 prochains jours).
"""

import argparse
import csv
import logging
import os
import sys
from datetime import date

from scripts import injuries
from scripts.config import EXPORTS_DIR, load_league, load_settings, season_reco_tab
from scripts.draft.pool import load_pool
from scripts.season import opponents, report
from scripts.draft.engine import CATEGORY_ORDER
from scripts.season.engine import optimize_team, project_team, standings_projection, gp_inconsistencies
from scripts.season.schedule import load_games
from scripts.yahoo import public

log = logging.getLogger("stbl.season")


def _pool(season, phase, fallback=None):
    try:
        pool = load_pool(season=season, phase=phase)
        pool.phase = phase
        return pool
    except RuntimeError:
        if fallback:
            log.warning("Pas de projections %s : utilisation de %s.", phase, fallback)
            pool = load_pool(season=season, phase=fallback)
            pool.phase = fallback
            return pool
        log.warning("Pas de projections %s.", phase)
        return None


def rosters_from_sheet(book, league):
    """Effectifs lus dans l'onglet bdd : colonne Team Season (sinon Team Draft, juste après la draft)."""
    from scripts import bdd

    gs = league.get("google_sheets", {})
    pairs, column = bdd.season_assignments(bdd.read_rows(book, gs), gs)
    managers = league["draft"].get("order") or []
    rosters = {m: {"players": [], "games": {}} for m in managers}
    ignored = set()
    for manager, player in pairs:
        if manager not in rosters:
            ignored.add(manager)
            continue
        rosters[manager]["players"].append({"player": player, "player_id": "", "nba_team": "", "positions": "",
                                            "slot": "", "status": ""})
    tab = gs.get("projections_tab") or "bdd"
    if ignored:
        log.warning("Onglet %s : managers inconnus de Draft | Order ignorés : %s", tab, ", ".join(sorted(ignored)))
    log.info("[Saison] Effectifs lus dans l'onglet %s (colonne %s) : %d joueurs.", tab, column,
             sum(len(v["players"]) for v in rosters.values()))
    return rosters


def compute(settings, league, today=None, book=None, roster_source=None):
    season = settings["active_season"]
    conf = league.get("season", {})
    league_id = str(league.get("yahoo", {}).get("league_id") or "").strip()
    source = (roster_source or conf.get("roster_source", "yahoo")).lower()
    if source == "yahoo" and not league_id:
        raise ValueError("ID de ligue Yahoo absent (onglet settings > ID de la ligue Yahoo).")
    timeout = settings.get("http", {}).get("timeout", 30)

    lt_pool = _pool(season, conf.get("lt_phase", "lt"), fallback="draft")
    st_pool = _pool(season, conf.get("st_phase", "st"))
    games = load_games(season, timeout=timeout)
    start = min(g[0] for g in games)
    today = today or date.today()
    if today.isoformat() < start:
        today = date.fromisoformat(start)
    if "_injuries" not in league:
        league = dict(league, _injuries=injuries.load(league, settings, book=book, today=today,
                                                     write=book is not None, timeout=timeout))

    team_names = league.get("yahoo", {}).get("teams") or {}
    names = {v: k for k, v in team_names.items()}
    standings = {}
    if league_id:
        try:
            standings = public.standings(league_id, timeout)
        except (public.PublicPageError, OSError) as exc:
            if source == "yahoo":
                raise
            log.warning("Classement Yahoo indisponible (%s) : projection sans stats réelles.", exc)
    teams = []
    horizon = int(conf.get("st_days", 15))
    if source == "sheet":
        if book is None:
            raise ValueError("Effectifs de l'onglet du classeur demandés, mais Google Sheets n'est pas utilisé "
                             "(option --no-sheet ?).")
        for manager, roster in rosters_from_sheet(book, league).items():
            name = team_names.get(manager, manager)
            teams.append(project_team(manager, name, roster, standings.get(name), lt_pool, st_pool, games,
                                      today, horizon, league))
    else:
        for t in public.teams(league_id, timeout):
            roster = public.roster(league_id, t["team_id"], timeout)
            manager = names.get(t["name"], t["name"])
            teams.append(project_team(manager, t["name"], roster, standings.get(t["name"]), lt_pool, st_pool,
                                      games, today, horizon, league))
    if getattr(lt_pool, "phase", None) != "draft":   # les projections de draft sont sur la saison entière
        bad = gp_inconsistencies(teams)
        if bad:
            log.warning("%d joueur(s) avec plus de matchs projetés (lt) que de matchs restants au calendrier : "
                        "une source ROS donne peut-être des totaux sur la saison entière. Ex. : %s", len(bad),
                        ", ".join(f"{n} ({g:.0f} pour {s} restants)" for n, g, s in bad[:5]))
    unknown = sorted({p.display or p.name for t in teams for p in t.players if not p.found})
    if unknown:
        log.warning("%d joueur(s) sans projection (ignorés) : %s", len(unknown), ", ".join(unknown[:15]))
    cats = [c for c in CATEGORY_ORDER if float(league["categories"].get(c, 0) or 0) > 0]
    weights = [float(league["categories"][c]) for c in cats]
    manager = league["draft"].get("my_team")
    league_rate = opponents.calibrate(teams, games, today, manager, conf)
    log.info("[Saison] Taux d'alignement des adversaires : ligue %.0f %% (%s).", 100 * league_rate,
             ", ".join(f"{t.manager} {100 * t.lineup['applied']:.0f} %" for t in teams if t.manager != manager))
    my_team = next((team for team in teams if team.manager == manager), None)
    if my_team is not None:
        optimize_team(my_team, [team for team in teams if team is not my_team], cats, weights)
    else:
        log.warning("Manager %r absent des rosters Yahoo : optimisation du roster ignorée.", manager)
    proj = standings_projection(teams, cats, weights, sims=int(conf.get("simulations", 2000)))
    return {"teams": teams, "categories": cats, "projection": proj, "today": today,
            "my_team": league["draft"].get("my_team"), "unknown": unknown, "league_rate": league_rate,
            "weights": weights,
            "context": {"lt_pool": lt_pool, "st_pool": st_pool, "games": games, "today": today, "horizon": horizon,
                        "league": league,
                        # stats réelles de la saison : valeur perçue des joueurs (équilibre des échanges)
                        "season_pool": _pool(season, conf.get("season_phase", "season"))}}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Module saison STBL")
    parser.add_argument("command", choices=["update", "moves", "simulate", "analysis"])
    parser.add_argument("--no-sheet", action="store_true", help="ne pas écrire dans Google Sheets")
    parser.add_argument("--date", help="date de calcul AAAA-MM-JJ (défaut : aujourd'hui)")
    parser.add_argument("--rosters", choices=["yahoo", "sheet"],
                        help="effectifs : Yahoo ou onglet bdd du classeur (sinon réglage de l'onglet settings)")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    settings, league = load_settings(), load_league()
    gs = league.get("google_sheets", {})
    book = None
    if not args.no_sheet and gs.get("draft_spreadsheet_id"):
        from scripts import config_sheet
        from scripts.sheets import open_spreadsheet
        book = open_spreadsheet(gs["draft_spreadsheet_id"], settings)
        if gs.get("config_tab"):
            league = config_sheet.pull(book, gs["config_tab"])
    if args.command == "analysis":
        return _analysis(settings, league, book)
    try:
        result = compute(settings, league, date.fromisoformat(args.date) if args.date else None,
                         book=book, roster_source=args.rosters)
    except (ValueError, RuntimeError, public.PublicPageError) as exc:
        log.error("%s", exc)
        return 1
    if args.command == "moves":
        return _moves(result, settings, league, book)
    if args.command == "simulate":
        return _simulate(result, settings, league, book)
    games_dvp, tonight_rows = [], None
    if book is not None:
        try:     # défense contre chaque poste (ESPN) : facultatif, jamais bloquant
            from scripts.season import dvp
            games_dvp = dvp.update(book, league, settings)
        except Exception as exc:
            log.warning("[DvP] Onglet dvp non mis à jour (%s).", exc)
        from scripts.season import tonight
        tonight_rows = tonight.block(result, games_dvp, league)
    season_rows = report.season_rows(result, league, tonight_rows)
    roster_rows = report.roster_rows(result)
    os.makedirs(EXPORTS_DIR, exist_ok=True)
    for name, rows in (("season_reco", season_rows), ("season_reco_rosters", roster_rows)):
        path = os.path.join(EXPORTS_DIR, f"{name}_{settings['active_season']}.csv")
        with open(path, "w", encoding="utf-8-sig", newline="") as fh:
            csv.writer(fh, delimiter=";").writerows(rows)
    if book is not None:
        from scripts.sheets import rename_tab, write_tab
        tab = season_reco_tab(league)
        if tab == "season_reco":
            rename_tab(book, "season", tab)     # ancien nom de l'onglet : renommé, pas dupliqué
        write_tab(book, tab, season_rows, style=True, highlight=league["draft"].get("my_team"))
    print(report.console(result))
    if book is not None and not games_dvp:     # projections écrites ; l'avertissement remonte dans runs
        from scripts.cloud import WARNING_RC
        return WARNING_RC
    return 0


def _moves(result, settings, league, book):
    from scripts.season import moves

    try:
        out = moves.simulate(result, league)
    except moves.MovesError as exc:
        log.error("%s", exc)
        return 1
    rows = moves.rows(out)
    os.makedirs(EXPORTS_DIR, exist_ok=True)
    path = os.path.join(EXPORTS_DIR, f"moves_reco_{settings['active_season']}.csv")
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        csv.writer(fh, delimiter=";").writerows(rows)
    if book is not None:
        from scripts.sheets import write_rows
        if len(rows) >= moves.SIM_ROW:
            log.warning("[Moves] %d lignes : tronquées à %d pour laisser la place au bloc Simuler un mouvement "
                        "(ligne %d) ; réduisez Optim | Moves | Max results.", len(rows), moves.SIM_ROW - 1,
                        moves.SIM_ROW)
        write_rows(book, league.get("google_sheets", {}).get("moves_reco_tab") or "moves_reco", rows,
                   1, moves.SIM_ROW - 1, style=True, highlight=league["draft"].get("my_team"))
    print(moves.console(out))
    return 0


def _analysis(settings, league, book):
    """Analyse draft -> saison à date (onglet season_analysis) : onglet yahoo + phases draft et season."""
    from scripts.config import games_cap
    from scripts.season import analysis

    if book is None:
        log.error("Analyse : le classeur est nécessaire (onglet yahoo : draft, rosters, Team Log).")
        return 1
    gs = league.get("google_sheets", {})
    season = settings["active_season"]
    draft_pool = _pool(season, "draft")
    real_pool = _pool(season, (league.get("season") or {}).get("season_phase", "season"))
    if draft_pool is None or real_pool is None:
        log.error("Analyse : projections de la phase draft ou stats réelles (phase season) absentes de la base.")
        return 1
    from scripts.sheets import read_range, write_tab
    try:
        yahoo_rows = read_range(book, gs.get("yahoo_tab", "yahoo"), "A1:BX3000")
        picks, rosters, team_log = analysis.read_yahoo_tab(yahoo_rows)
    except ValueError as exc:
        log.error("%s", exc)
        return 1
    if not team_log:
        log.error("Analyse : bloc Team Log vide dans l'onglet yahoo (Yahoo > Standings + Team Log).")
        return 1
    try:     # rotation de draft saisie dans bdd (colonne GP draft, comme le bloc draft de board)
        draft_games = analysis.read_draft_games(read_range(book, gs.get("projections_tab") or "bdd", "A1:CZ4000"))
    except Exception as exc:
        log.warning("Analyse : colonne GP draft de bdd non lue (%s) : rotation de l'assistant de draft.", exc)
        draft_games = None
    if draft_games is None:
        log.warning("Analyse : colonne « GP draft » absente de bdd : rotation de l'assistant de draft utilisée.")
    transactions = analysis.read_transactions(yahoo_rows)
    timeline = None
    if transactions is None:
        log.warning("Analyse : bloc des transactions absent de l'onglet yahoo (Yahoo > Standings + Team Log) : "
                    "départs classés en joueurs libres, sans bilan des mouvements.")
    else:
        timeline = _games_timeline(season)
    cats = [c for c in CATEGORY_ORDER if float(league["categories"].get(c, 0) or 0) > 0]
    weights = [float(league["categories"][c]) for c in cats]
    result = analysis.analyze(draft_pool, real_pool, picks, rosters, team_log, games_cap(league), cats, weights,
                              draft_games=draft_games, transactions=transactions, timeline=timeline)
    rows = analysis.rows(result, me=league.get("draft", {}).get("my_team"), today=date.today())
    os.makedirs(EXPORTS_DIR, exist_ok=True)
    path = os.path.join(EXPORTS_DIR, f"season_analysis_{season}.csv")
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        csv.writer(fh, delimiter=";").writerows(rows)
    write_tab(book, gs.get("season_analysis_tab") or "season_analysis", rows, style=True,
              highlight=league["draft"].get("my_team"))
    s = result["summary"]
    for m in sorted(result["managers"], key=lambda x: -s[x]["real"]):
        v = s[m]
        print(f"{m:10} draft {v['draft']:5.1f} -> attendu à date {v['expected']:5.1f} | blessures {v['injury']:+5.1f} "
              f"régime {v['perf']:+5.1f} rotation {v['rotation']:+5.1f} échanges {v['trade']:+5.1f} "
              f"libres {v['fa']:+5.1f} "
              f"reste {v['rest']:+5.1f} -> réel {v['real']:5.1f}")
    return 0


def _games_timeline(season):
    """Matchs joués à chaque date : photos de history.sqlite, sinon prorata du calendrier NBA."""
    from scripts.config import HISTORY_PATH
    from scripts.season import analysis

    history, games = None, None
    if os.path.exists(HISTORY_PATH):
        try:
            history = analysis.read_games_history(HISTORY_PATH, season)
        except Exception as exc:
            log.warning("Analyse : history.sqlite illisible (%s) : prorata du calendrier.", exc)
    if not history:
        log.warning("Analyse : pas de photos des stats dans history.sqlite : matchs avant / après chaque "
                    "transaction estimés au prorata du calendrier.")
        try:
            games = load_games(season)
        except Exception as exc:
            log.warning("Analyse : calendrier NBA indisponible (%s) : prorata des jours.", exc)
    return analysis.Timeline(history, games, today=date.today().isoformat())


def _simulate(result, settings, league, book):
    """Simuler un mouvement (Moves | Team 1 / Team 2) : bloc de moves_reco à partir de la ligne SIM_ROW ;
    joueur libre de Moves | Free agent sim : onglet fa_sim (l'un, l'autre ou les deux)."""
    from scripts.season import fa_sim, moves

    simulated = (league.get("moves") or {}).get("simulate") or {}
    trade = any(str(n).strip() for side in ("team1", "team2") for n in simulated.get(side) or [])
    rc = 0
    if fa_sim.wanted(league):
        rc = _fa_sim(result, settings, league, book)
        if not trade:
            return rc
    try:
        out = moves.simulate_trade(result, league)
    except moves.MovesError as exc:
        log.error("%s", exc)
        return 1
    rows = moves.simulation_rows(out)
    os.makedirs(EXPORTS_DIR, exist_ok=True)
    path = os.path.join(EXPORTS_DIR, f"moves_simulation_{settings['active_season']}.csv")
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        csv.writer(fh, delimiter=";").writerows(rows)
    if book is not None:
        from scripts.sheets import write_rows
        write_rows(book, league.get("google_sheets", {}).get("moves_reco_tab") or "moves_reco", rows, moves.SIM_ROW,
                   style=True, highlight=league["draft"].get("my_team"))
    print(moves.simulation_console(out))
    return rc


def _fa_sim(result, settings, league, book):
    """Simuler un joueur libre (Moves | Free agent sim) : onglet fa_sim."""
    from scripts.season import fa_sim

    try:
        out = fa_sim.simulate(result, league, fa_sim.load_logs(book, league))
    except (fa_sim.FaSimError, ValueError) as exc:
        log.error("%s", exc)
        return 1
    rows = fa_sim.rows(out)
    os.makedirs(EXPORTS_DIR, exist_ok=True)
    path = os.path.join(EXPORTS_DIR, f"fa_sim_{settings['active_season']}.csv")
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        csv.writer(fh, delimiter=";").writerows(rows)
    if book is not None:
        from scripts.sheets import write_tab
        write_tab(book, league.get("google_sheets", {}).get("fa_sim_tab") or "fa_sim", rows, style=True,
                  highlight=league["draft"].get("my_team"))
    print(fa_sim.console(out))
    return 0


if __name__ == "__main__":
    from scripts.cloud import run_synced

    sys.exit(run_synced(main, write=False))

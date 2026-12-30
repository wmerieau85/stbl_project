"""Page web de board : fabriquée ici, affichée par l'application web Apps Script du classeur.

    python -m scripts.web                # relit les onglets et réécrit l'onglet web
    python -m scripts.web --out page.html # écrit la page dans un fichier, sans toucher au classeur

Pas de nouveau calcul : la page reprend season_reco (ce soir, effectifs, classement, catégories), moves_reco (recherche
et simulation) et bdd (joueurs libres, même tri que board ; stats pondérées par les matchs lt / st, comme board). Les tableaux sont retrouvés par leur titre et leurs en-têtes, pas par
leur position. L'onglet web (masqué) porte la page encodée en base64, en morceaux car une cellule est limitée à
50 000 caractères : ligne 1 = date et longueur totale, puis un morceau par ligne (lus par doGet, stbl_menu.gs).
Les boutons de la page (Tout rafraîchir, Simuler) appellent les fonctions web* de stbl_menu.gs, qui lancent les mêmes
commandes que le menu ; la page relit ensuite ses données, placées entre DATA et END.
"""

import argparse
import base64
import json
import logging
import os
import re
import sys

from scripts.cloud import WARNING_RC
from scripts.config import load_bootstrap, load_league, season_reco_tab

log = logging.getLogger("stbl.web")

WEB_TAB = "web"               # même nom dans stbl_menu.gs (WEB_TAB)
CHUNK = 40000
FREE_AGENTS = 10              # par phase, comme board
TEMPLATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web_page.html")
MARK = "/*DATA*/null/*END*/"
CATS = ("FG%", "3P", "FT%", "REB", "AST", "STL", "BLK", "TO", "PTS")       # ordre voulu dans toute la page
BDD_CATS = tuple({"REB": "TRB"}.get(c, c) for c in CATS)
RATIOS = {"FG%": ("FG", "FGA"), "FT%": ("FT", "FTA")}
STATS = ("G", "MIN") + BDD_CATS                                            # joueurs libres
GAMES = re.compile(r"\s*(.+?) \d+/\d+ \(st (\d+) \+ lt (\d+)\),?")        # « Matchs alignés (reçus) » de moves_reco


def _get(row, i):
    return row[i] if i is not None and i < len(row) else ""


def _text(value):
    return str(value).strip()


def _num(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _find(rows, prefix, start=0):
    """Index de la première ligne dont la 1re cellule commence par `prefix`, sinon None."""
    return next((i for i in range(start, len(rows)) if _text(_get(rows[i], 0)).startswith(prefix)), None)


def _table(rows, head):
    """[{en-tête: valeur}] : lignes sous l'en-tête `head`, jusqu'à la première ligne vide."""
    names = [_text(c) for c in rows[head]] if head < len(rows) else []
    out = []
    for row in rows[head + 1:]:
        if not any(_text(c) for c in row):
            break
        out.append({n: _get(row, i) for i, n in enumerate(names) if n})
    return out


def _block(rows, title):
    """Tableau placé sous le titre `title` (liste vide si le bloc manque)."""
    i = _find(rows, title)
    return _table(rows, i + 1) if i is not None else []


def _between(text, left, right):
    """Texte entre deux repères (« Mes catégories (X) » -> X), vide si absent."""
    if left not in text:
        return ""
    return text.split(left, 1)[1].rsplit(right, 1)[0].strip()


def tonight(rows):
    i = _find(rows, "Ce soir")
    if i is None:
        return {"title": "", "players": [], "info": "Bloc « Ce soir » absent."}
    title = _text(rows[i][0])
    out = {"title": title.split(":", 1)[-1].strip() if ":" in title else "", "players": [], "info": ""}
    lines = []
    for row in rows[i + 1:]:
        if not any(_text(c) for c in row):
            break
        lines.append(row)
    if not lines:              # bloc non calculé : le message est à droite du titre
        out["info"] = _text(_get(rows[i], 1))
        return out
    names = [_text(c) for c in lines[0]]
    if "Verdict" not in names:
        out["info"] = _text(lines[0][0])
        return out
    for row in lines[1:]:
        line = {n: _get(row, k) for k, n in enumerate(names)}
        if not _text(line["Verdict"]):          # sans match, blessés, « aucun de mes joueurs »
            out["info"] = " ".join(filter(None, [out["info"], _text(row[0])]))
            continue
        out["players"].append({
            "name": line["Joueur"], "match": line["Match"], "time": line["Heure (Paris)"],
            "defense": line["Défense adverse"],
            "stats": [_tonight_stat(line, c) for c in CATS],
            "gain": _num(line["Gain du match (pts roto)"]), "verdict": line["Verdict"]})
    return out


def _tonight_stat(line, cat):
    """Stat du bloc « Ce soir » ; ses pourcentages sont en points (44.0), ceux de la page en fraction."""
    value = _num(line["3PM" if cat == "3P" else cat])
    return value / 100 if value is not None and cat in RATIOS else value


def season(rows):
    """Blocs de season_reco : mon équipe, classement, catégories, effectif."""
    title = _find(rows, "Mes catégories (")
    me = _between(_text(rows[title][0]), "(", ")") if title is not None else ""
    standings = _block(rows, "Classement projeté")
    mine = next((r for r in standings if r["Manager"] == me), {})
    return {
        "me": me,
        "date": _text(_get(rows[0], 0)).rsplit(" ", 1)[-1] if rows else "",
        "standings": [{"rank": r["Rang"], "manager": r["Manager"], "points": _num(r["Pts projetés"]),
                       "first": _num(r["Chances 1er"]), "podium": _num(r["Chances top 3"]),
                       "real": _num(r["Pts réels"]), "real_rank": r["Rang réel"]} for r in standings],
        "categories": [{"cat": c["Catégorie"], "points": _num(mine.get(f"Pts {c['Catégorie']}")),
                        "gain": _num(c["Pour +1 pt"]), "margin": _num(c["Marge avant -1 pt"])}
                       for c in _block(rows, "Mes catégories (")],
        "roster": [{"name": r["Joueur"], "pos": r["Postes"], "nba": r["NBA"],
                    "lt": _games(r["Matchs affectés LT"]), "st": _games(r["Matchs affectés ST"]),
                    "out": r["Blessé jusqu'au"]} for r in _block(rows, "Mon effectif (")],
        "teams": _teams(rows),
    }


def _games(value):
    return int((_num(value) or 0) + 0.5)          # arrondi comme ARRONDI dans board


def projections(rows, gs):
    """{(phase, joueur): {stat par match}} de bdd, phases lt et st."""
    from scripts import bdd

    if not rows:
        return {}
    cols = bdd.layout(gs)
    names = [_text(c) for c in rows[0]]
    wanted = {*BDD_CATS, *(n for pair in RATIOS.values() for n in pair)}
    index = {n: names.index(n) for n in wanted if n in names}               # 1re occurrence : stats par match
    out = {}
    for r in rows[1:]:
        phase, name = _text(_get(r, cols["phase"])).lower(), _text(_get(r, cols["player"])).lower()
        if name and phase in ("lt", "st"):
            out.setdefault((phase, name), {n: _num(_get(r, i)) or 0 for n, i in index.items()})
    return out


def weighted(stats, players):
    """Les 9 catégories de `players` ([(nom, matchs lt, matchs st)]) par match, pondérées par ces matchs : même calcul
    que board. Les pourcentages viennent des tirs réussis et tentés. None sans match ni projection."""
    parts = [(stats[phase, _text(name).lower()], games) for name, *both in players
             for phase, games in zip(("lt", "st"), both) if games and (phase, _text(name).lower()) in stats]
    total = sum(games for _, games in parts)
    if not total:
        return None

    def mean(key):
        return sum(line.get(key, 0) * games for line, games in parts) / total
    out = []
    for cat in BDD_CATS:
        if cat in RATIOS:
            made, tried = (mean(k) for k in RATIOS[cat])
            out.append(made / tried if tried else None)
        else:
            out.append(mean(cat))
    return out


def add_stats(data, stats):
    """Complète l'effectif et les mouvements avec les 9 catégories pondérées."""
    for r in data["season"]["roster"]:
        r["stats"] = weighted(stats, [(r["name"], r["lt"], r["st"])])
    for m in data["search"]["moves"] + data["sim"]["moves"] + data["sim"].get("counters", []):
        got = [(name, int(lt), int(st)) for name, st, lt in GAMES.findall(_text(m["games"]))]
        m["got"] = [{"name": g[0], "lt": g[1], "st": g[2], "stats": weighted(stats, [g])} for g in got]
        if len(got) > 1:
            m["got"].append({"name": "Ensemble", "lt": sum(g[1] for g in got), "st": sum(g[2] for g in got),
                             "stats": weighted(stats, got)})
    return data


def _teams(rows):
    """{manager: [joueurs]} : effectifs des 15 équipes (choix des joueurs à simuler)."""
    out = {}
    for r in _block(rows, "Effectifs des"):
        out.setdefault(_text(r["Manager"]), []).append(r["Joueur"])
    return out


def _moves(rows):
    """Bloc de moves_reco : date, libellé, mouvements (recherche ou simulation, même disposition)."""
    head = _find(rows, "#")
    label = _find(rows, "Mouvement", 1)
    out = {"date": _text(_get(rows[0], 0)).rsplit(" ", 1)[-1] if rows else "",
           "search": _text(_get(rows[label], 1)) if label is not None else "", "moves": [], "message": ""}
    for r in _table(rows, head) if head is not None else []:
        if not _text(r["#"]):                   # « aucun échange... »
            out["message"] = _text(r["Je cède"])
            continue
        out["moves"].append({
            "give": r["Je cède"], "get": r["Je reçois"], "manager": r["Manager"], "status": r["Statut"],
            "mine": _num(r["Gain roto (moi)"]), "theirs": _num(r["Gain roto (partenaire)"]),
            "games": r["Matchs alignés (reçus)"], "first": _num(r["Titre (%)"]), "podium": _num(r["Podium (%)"]),
            "gap": _num(r.get("Écart perçu (%)")),
            "cats": [[n[:-len(" (pts)")], _num(v)] for n, v in r.items() if n.endswith(" (pts)")]})
    return out


def moves(rows):
    """Recherche de mouvements (moves_reco, au-dessus de la ligne de simulation)."""
    from scripts.season.moves import SIM_ROW

    return _moves(rows[:SIM_ROW - 1])


def simulation(rows):
    """Dernière simulation d'échange (moves_reco, à partir de SIM_ROW), avec l'avant / après de chaque équipe et les
    contre-propales."""
    from scripts.season.moves import COUNTER_TITLE, SIM_ROW

    rows = rows[SIM_ROW - 1:]
    start = _find(rows, COUNTER_TITLE)
    counters = _moves(rows[start:]) if start is not None else {"moves": [], "message": ""}
    return {**_moves(rows), "counters": counters["moves"], "counter_message": counters["message"], "teams": [[_text(r[0]).split(" : ", 1)[-1], _text(_get(r, 1))] for r in rows
                                      if _text(_get(r, 0)).startswith("Team ")]}


def free_agents(rows, gs):
    """{phase: joueurs sans équipe dans bdd (Team Season vide), triés par RANG} : même liste que board."""
    from scripts import bdd

    cols = bdd.layout(gs)
    out = {"lt": [], "st": []}
    if not rows or cols["team_season"] is None:
        return out
    names = [_text(c) for c in rows[0]]
    index = {n: names.index(n) for n in (*STATS, "RANG") if n in names}     # 1re occurrence : stats par match
    if "RANG" not in index:
        return out
    for phase, players in out.items():
        found = [r for r in rows[1:] if _text(_get(r, cols["phase"])).lower() == phase
                 and _text(_get(r, cols["player"])) and not _text(_get(r, cols["team_season"]))
                 and _num(_get(r, index["RANG"])) is not None]
        found.sort(key=lambda r: r[index["RANG"]])
        players += [[_get(r, cols["player"])] + [_num(_get(r, index.get(s))) for s in STATS]
                    for r in found[:FREE_AGENTS]]
    return out


def page(data):
    """Page HTML complète : données posées en JSON, « < » échappé pour ne jamais fermer la balise script."""
    with open(TEMPLATE, encoding="utf-8") as fh:
        template = fh.read()
    if template.count(MARK) != 1:
        raise ValueError(f"Repère {MARK} absent de {os.path.basename(TEMPLATE)}.")
    text = json.dumps(data, ensure_ascii=False, allow_nan=False).replace("<", "\\u003c")
    text = text.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    return template.replace(MARK, MARK.replace("null", text))


def chunks(html, stamp):
    """Lignes de l'onglet web : [date, longueur du texte encodé], puis un morceau par ligne."""
    text = base64.b64encode(html.encode("utf-8")).decode("ascii")
    return [[stamp, len(text)]] + [[text[i:i + CHUNK]] for i in range(0, len(text), CHUNK)]


def _read(book, tab):
    """Valeurs brutes d'un onglet (nombres non formatés), [] s'il n'existe pas."""
    import gspread

    try:
        return book.worksheet(tab).get_all_values(value_render_option="UNFORMATTED_VALUE")
    except gspread.WorksheetNotFound:
        log.warning("Onglet %s absent : bloc vide dans la page.", tab)
        return []


def build(book, league, moment):
    gs = league.get("google_sheets") or {}
    reco = _read(book, gs.get("moves_reco_tab") or "moves_reco")
    bdd_rows = _read(book, gs.get("projections_tab") or "bdd")
    data = {"updated": moment.strftime("%d/%m/%Y à %H:%M"), "built": moment.strftime("%Y%m%d%H%M%S"),
            "sheet": f"https://docs.google.com/spreadsheets/d/{load_bootstrap()['spreadsheet_id']}",
            "cats": list(CATS), **_season_data(_read(book, season_reco_tab(league))),
            "search": moves(reco), "sim": simulation(reco),
            "free": free_agents(bdd_rows, gs)}
    return add_stats(data, projections(bdd_rows, gs))


def _season_data(rows):
    return {"season": season(rows), "tonight": tonight(rows)}


def push(book, html, stamp):
    """Écrit l'onglet web, masqué à sa création (réaffiché à la main, il le reste)."""
    from scripts.sheets import write_tab

    new = WEB_TAB not in [ws.title for ws in book.worksheets()]
    write_tab(book, WEB_TAB, chunks(html, stamp))
    if new:
        book.worksheet(WEB_TAB).hide()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Page web de board")
    parser.add_argument("--out", help="fichier HTML à écrire, sans toucher au classeur")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    from scripts.run import now, stamp
    from scripts.sheets import open_spreadsheet

    try:
        boot = load_bootstrap()
        book = open_spreadsheet(boot["spreadsheet_id"], {"google": boot.get("google", {})})
        moment = now()
        html = page(build(book, load_league(), moment))
        if args.out:
            with open(args.out, "w", encoding="utf-8") as fh:
                fh.write(html)
        else:
            push(book, html, stamp(moment))
    except Exception as exc:     # la page ne doit jamais faire échouer un calcul : la précédente reste affichée
        log.warning("Page web non mise à jour (%s: %s).", type(exc).__name__, exc)
        return WARNING_RC
    log.info("Page web à jour (%d Ko).", len(html) // 1024)
    return 0


if __name__ == "__main__":
    sys.exit(main())

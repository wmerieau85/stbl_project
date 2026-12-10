"""Défense contre chaque poste (FantasyPros « NBA Defense vs. Position ») : onglet dvp.

Pour chaque poste (PG, SG, SF, PF, C), statistiques concédées par match par chaque équipe aux joueurs de ce
poste, depuis le début de la saison : PTS, REB, AST, 3PM, STL, BLK, TO, FG%, FT%. Une ligne « Moyenne ligue »
par poste sert de référence (un écart à la moyenne = match plus ou moins favorable).

La page ne publie pas de tableau HTML : les données sont dans le JSON `window.FP.reportConfig`
(table.rows : une ligne par équipe). Une adresse par poste :
    https://www.fantasypros.com/nba/defense-vs-position.php?position=SG&year=2026

Le tableau complet (30 équipes) n'est servi qu'à un visiteur connecté (un compte gratuit suffit) ; en
anonyme, FantasyPros n'en donne que 5. Accès, dans l'ordre, selon les secrets GitHub (variables
d'environnement) présents :
    FANTASYPROS_USER + FANTASYPROS_PASSWORD : connexion par le formulaire de FantasyPros ;
    FANTASYPROS_COOKIE : en-tête Cookie copié du navigateur connecté (secours si la connexion échoue).
Un poste lu avec moins de 30 équipes est écarté ; il faut les 5 postes pour réécrire l'onglet.
"""

import json
import logging
import os
import re
from datetime import date
from html.parser import HTMLParser
from urllib.parse import urljoin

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
MIN_TEAMS = 30
LOGIN_URL = "https://secure.fantasypros.com/accounts/login/"
ENV_USER, ENV_PASSWORD, ENV_COOKIE = "FANTASYPROS_USER", "FANTASYPROS_PASSWORD", "FANTASYPROS_COOKIE"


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


def logged_in(html):
    """True / False selon FP.navigationSettings.isLoggedIn ; None si l'indication est absente."""
    match = re.search(r'"isLoggedIn"\s*:\s*(true|false)', html or "")
    return None if match is None else match.group(1) == "true"


class _LoginForm(HTMLParser):
    """Formulaire contenant un champ mot de passe : adresse d'envoi, champs cachés, noms des champs."""

    def __init__(self):
        super().__init__()
        self.forms, self._current = [], None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "form":
            self._current = {"action": attrs.get("action") or "", "hidden": {}, "user": None, "password": None}
            self.forms.append(self._current)
        elif tag == "input" and self._current is not None and attrs.get("name"):
            kind, name = (attrs.get("type") or "text").lower(), attrs["name"]
            if kind == "hidden":
                self._current["hidden"][name] = attrs.get("value") or ""
            elif kind == "password" and self._current["password"] is None:
                self._current["password"] = name
            elif kind in ("text", "email") and self._current["user"] is None:
                self._current["user"] = name

    def handle_endtag(self, tag):
        if tag == "form":
            self._current = None


def login_form(html, url=LOGIN_URL):
    """{action, hidden, user, password} du formulaire de connexion, ou None."""
    parser = _LoginForm()
    parser.feed(html or "")
    for form in parser.forms:
        if form["password"] and form["user"]:
            return dict(form, action=urljoin(url, form["action"]))
    return None


def login(http, user, password):
    """Connexion par le formulaire (la session de http garde le cookie) ; True si elle semble acceptée."""
    page = http.get_text(LOGIN_URL)
    form = login_form(page)
    if form is None:
        log.warning("[DvP] Formulaire de connexion FantasyPros introuvable.")
        return False
    data = dict(form["hidden"], **{form["user"]: user, form["password"]: password})
    answer = http.post_text(form["action"], data, headers={"Referer": LOGIN_URL})
    if answer is None:
        return False
    state = logged_in(answer)
    if state is not None:
        return state
    return login_form(answer) is None      # formulaire renvoyé = identifiants refusés


def cookie_header(value):
    """Secret FANTASYPROS_COOKIE -> en-tête Cookie (« Cookie: » éventuel retiré), ou None si invalide."""
    value = (value or "").strip()
    if value.lower().startswith("cookie:"):
        value = value[len("cookie:"):].strip()
    return value if "=" in value else None


def _accesses(credentials):
    """[(nom, en-têtes, identifiants de connexion)] à essayer dans l'ordre."""
    out = []
    user, password = credentials.get(ENV_USER), credentials.get(ENV_PASSWORD)
    if user and password:
        out.append(("identifiants", None, (user, password)))
    if credentials.get(ENV_COOKIE):
        header = cookie_header(credentials[ENV_COOKIE])
        if header:
            out.append(("cookie", {"Cookie": header}, None))
        else:
            log.warning("[DvP] %s : collez l'en-tête Cookie complet (nom=valeur; nom=valeur...).", ENV_COOKIE)
    if not out:
        log.warning("[DvP] Aucun accès FantasyPros configuré (secrets %s / %s ou %s) : en anonyme, "
                    "seules 5 équipes sont servies.", ENV_USER, ENV_PASSWORD, ENV_COOKIE)
        out.append(("anonyme", None, None))
    return out


def _read(http, position, season, headers):
    """Lignes d'un poste, ou None (page indisponible, illisible ou incomplète : signalé)."""
    url = URL.format(position=position, year=season_year(season))
    html = http.get_text(url, headers=headers) if headers else http.get_text(url)
    if html is None:
        log.warning("[DvP] %s : page indisponible.", position)
        return None
    try:
        teams = parse(html)
    except DvpError as exc:
        log.warning("[DvP] %s : %s.", position, exc)
        return None
    if len(teams) < MIN_TEAMS:
        state = {True: "connecté", False: "non connecté", None: "connexion inconnue"}[logged_in(html)]
        log.warning("[DvP] %s : %d équipes seulement (%s) : poste écarté.", position, len(teams), state)
        return None
    return teams


def fetch(season, http=None, positions=POSITIONS, credentials=None):
    """{poste: lignes} lus avec le premier accès qui donne le tableau complet ; postes en échec omis."""
    if http is None:
        from scripts.http_client import HttpClient
        http = HttpClient()
    if credentials is None:
        credentials = {k: os.environ.get(k, "") for k in (ENV_USER, ENV_PASSWORD, ENV_COOKIE)}
    for name, headers, account in _accesses(credentials):
        if account and not login(http, *account):
            log.warning("[DvP] Connexion FantasyPros refusée (identifiants, captcha ou formulaire changé).")
            continue
        first = _read(http, positions[0], season, headers)
        if first is None:
            if name == "cookie":
                log.warning("[DvP] Cookie FantasyPros expiré ou invalide : recopiez-le depuis le navigateur "
                            "(secret %s).", ENV_COOKIE)
            continue
        log.info("[DvP] Accès FantasyPros : %s.", name)
        data = {positions[0]: first}
        for position in positions[1:]:
            teams = _read(http, position, season, headers)
            if teams is not None:
                data[position] = teams
        return data
    return {}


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
    """Lit les 5 postes et écrit l'onglet dvp ; renvoie le nombre de postes écrits (0 : onglet inchangé)."""
    data = fetch(settings["active_season"], http)
    if len(data) < len(POSITIONS):     # un onglet partiel fausserait les comparaisons : on garde l'ancien
        missing = [p for p in POSITIONS if p not in data]
        log.warning("[DvP] Postes non lus : %s : onglet dvp inchangé.", ", ".join(missing))
        return 0
    from scripts.sheets import write_tab
    tab = (league.get("google_sheets") or {}).get("dvp_tab") or "dvp"
    write_tab(book, tab, rows(data))
    log.info("[DvP] Onglet %s mis à jour : %d postes x %d équipes.", tab, len(data),
             max(len(v) for v in data.values()))
    return len(data)

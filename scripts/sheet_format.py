"""Mise en forme commune des onglets écrits par STBL (season_reco, season_analysis, moves_reco, dvp...).

Les onglets sont faits de blocs séparés par une ligne vide. Dans chaque bloc :
- titre : première ligne d'au plus 2 cellules (titre, explication) -> gras, fond bleu clair ;
- en-tête : ligne de 3 libellés ou plus (juste sous le titre, ou en tête de bloc) -> gras, fond gris,
  bordure basse ;
- lignes « libellé : valeur » (2 cellules, hors tableau) -> libellé en gras ;
- colonnes en pourcentage (en-tête avec « % » ou « Chances », valeurs entre -1,5 et 1,5) -> format 0,0 % ;
- verdicts colorés (Jouer en vert, Garder le match en orange) ; mes lignes (nom de mon équipe) en jaune.
Les anciens formats de la zone écrite sont d'abord effacés : une cellule ne garde jamais le format d'un
contenu qui était là avant (ex. un nombre affiché en pourcentage parce que la ligne a bougé).
"""

TITLE, HEADER, LABEL, DATA = "title", "header", "label", "data"
BLUE = {"red": 0.81, "green": 0.89, "blue": 0.95}
GREY = {"red": 0.93, "green": 0.93, "blue": 0.93}
YELLOW = {"red": 1.0, "green": 0.95, "blue": 0.8}
COLORS = {"Jouer": {"red": 0.85, "green": 0.92, "blue": 0.83},
          "Garder le match": {"red": 0.99, "green": 0.9, "blue": 0.8}}
PCT_LIMIT = 1.5


def _filled(row):
    return [i for i, v in enumerate(row or []) if v not in ("", None)]


def _is_label(v):
    return isinstance(v, str) and v.strip() != ""


def layout(rows):
    """[(index de ligne, type, largeur du bloc)] : type TITLE / HEADER / LABEL / DATA (lignes vides omises)."""
    out, i = [], 0
    while i < len(rows):
        if not _filled(rows[i]):
            i += 1
            continue
        j = i
        while j < len(rows) and _filled(rows[j]):
            j += 1
        block = list(range(i, j))
        width = max(len(rows[k]) for k in block)
        kinds = dict.fromkeys(block, DATA)
        first = rows[i]
        start = i
        if len(_filled(first)) <= 2 and _is_label(first[0] if first else ""):
            kinds[i] = TITLE
            start = i + 1
        if start < j:
            head = rows[start]
            cells = _filled(head)
            if len(cells) >= 3 and all(_is_label(head[c]) for c in cells) and (start + 1 < j or start > i):
                kinds[start] = HEADER
        if not any(kinds[k] == HEADER for k in block):       # bloc sans tableau : lignes libellé / valeur
            for k in block[1 if kinds[i] == TITLE else 0:]:
                if len(_filled(rows[k])) == 2 and _is_label(rows[k][0]):
                    kinds[k] = LABEL
        out += [(k, kinds[k], width) for k in block]
        i = j
    return out


def percent_columns(rows, kinds):
    """{index d'en-tête: [colonnes en pourcentage]} : en-tête avec « % » ou « Chances » (pas « Pts »), toutes
    les valeurs numériques du tableau entre -PCT_LIMIT et PCT_LIMIT (fractions, pas des points de %)."""
    out = {}
    index = {k: kind for k, kind, _ in kinds}
    for k, kind, _ in kinds:
        if kind != HEADER:
            continue
        data = []
        r = k + 1
        while r < len(rows) and index.get(r) == DATA:
            data.append(rows[r])
            r += 1
        cols = []
        for c, name in enumerate(rows[k]):
            name = str(name)
            if not ("%" in name or name.startswith("Chances")) or name.startswith("Pts"):
                continue
            values = [row[c] for row in data if c < len(row) and isinstance(row[c], (int, float))]
            if values and all(abs(v) <= PCT_LIMIT for v in values):
                cols.append(c)
        if cols:
            out[k] = cols
    return out


def requests(sheet_id, rows, first_row=1, width=None, highlight=None):
    """Requêtes batchUpdate de mise en forme pour `rows` écrites à partir de la ligne first_row."""
    width = width or max((len(r) for r in rows), default=1)
    base = first_row - 1

    def rng(r0, r1, c0, c1):
        return {"sheetId": sheet_id, "startRowIndex": base + r0, "endRowIndex": base + r1,
                "startColumnIndex": c0, "endColumnIndex": c1}

    def cell_format(r, c0, c1, fmt, fields):
        return {"repeatCell": {"range": rng(r, r + 1, c0, c1), "cell": {"userEnteredFormat": fmt},
                               "fields": fields}}

    out = [{"repeatCell": {"range": rng(0, len(rows), 0, width), "cell": {"userEnteredFormat": {}},
                           "fields": "userEnteredFormat"}}]
    kinds = layout(rows)
    for k, kind, w in kinds:
        if kind == TITLE:
            out.append(cell_format(k, 0, w, {"backgroundColor": BLUE}, "userEnteredFormat.backgroundColor"))
            out.append(cell_format(k, 0, 1, {"backgroundColor": BLUE, "textFormat": {"bold": True, "fontSize": 11}},
                                   "userEnteredFormat(backgroundColor,textFormat)"))
            if len(rows[k]) > 1:
                out.append(cell_format(k, 1, w, {"backgroundColor": BLUE, "textFormat": {"italic": True}},
                                       "userEnteredFormat(backgroundColor,textFormat)"))
        elif kind == HEADER:
            out.append(cell_format(k, 0, w, {"backgroundColor": GREY, "textFormat": {"bold": True},
                                             "borders": {"bottom": {"style": "SOLID"}}},
                                   "userEnteredFormat(backgroundColor,textFormat,borders)"))
        elif kind == LABEL:
            out.append(cell_format(k, 0, 1, {"textFormat": {"bold": True}}, "userEnteredFormat.textFormat"))
        elif kind == DATA:
            row = rows[k]
            if highlight and highlight in row:
                out.append(cell_format(k, 0, w, {"backgroundColor": YELLOW}, "userEnteredFormat.backgroundColor"))
            for c, v in enumerate(row):
                if isinstance(v, str) and v in COLORS:
                    out.append(cell_format(k, c, c + 1, {"backgroundColor": COLORS[v], "textFormat": {"bold": True}},
                                           "userEnteredFormat(backgroundColor,textFormat)"))
    index = {k: kind for k, kind, _ in kinds}
    for k, cols in percent_columns(rows, kinds).items():
        end = k + 1
        while end < len(rows) and index.get(end) == DATA:
            end += 1
        for c in cols:
            out.append({"repeatCell": {"range": rng(k + 1, end, c, c + 1),
                                       "cell": {"userEnteredFormat": {"numberFormat": {"type": "PERCENT",
                                                                                       "pattern": "0.0%"}}},
                                       "fields": "userEnteredFormat.numberFormat"}})
    return out


def apply(ws, rows, first_row=1, width=None, highlight=None):
    """Met en forme la zone écrite (jamais bloquant : un échec laisse les valeurs telles quelles)."""
    import logging

    try:
        ws.spreadsheet.batch_update({"requests": requests(ws.id, rows, first_row, width, highlight)})
    except Exception as exc:
        logging.getLogger(__name__).warning("[Sheets] Mise en forme de '%s' non appliquée (%s).", ws.title, exc)

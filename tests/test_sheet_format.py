"""Mise en forme des blocs : titres, en-têtes, libellés, pourcentages, couleurs, effacement des formats."""
from scripts import sheet_format as F

ROWS = [
    ["Saison - projection au 2026-12-10"],
    ["Calcul", "stats réelles + st + lt"],
    ["Hypothèses", "texte"],
    [],
    ["Classement projeté"],
    ["Rang", "Manager", "Pts projetés", "Chances 1er", "Pts FG%", "Taux observé %"],
    [1, "Colo", 89.0, 0.604, 2.2, 95.0],
    [2, "Commish", 84.2, 0.164, 0.4, 88.0],
    [],
    ["Mes matchs", "Plafond restant", "Projetés", "Non utilisés"],
    ["G", 119, 119, 0],
    [],
    ["Ce soir (Commish)", "note"],
    ["Joueur", "Match", "FG%", "Verdict"],
    ["Anthony Davis", "vs IND", 53.6, "Jouer"],
    ["Naz Reid", "vs NYK", 37.8, "Garder le match"],
    ["Sans match : Ty Jerome"],
]


def test_layout_finds_titles_headers_and_labels():
    kinds = {k: kind for k, kind, _ in F.layout(ROWS)}
    assert kinds[0] == F.TITLE and kinds[1] == kinds[2] == F.LABEL
    assert kinds[4] == F.TITLE and kinds[5] == F.HEADER and kinds[6] == F.DATA
    assert kinds[9] == F.HEADER and kinds[10] == F.DATA                 # bloc sans titre
    assert kinds[12] == F.TITLE and kinds[13] == F.HEADER and kinds[16] == F.DATA
    assert 3 not in kinds and 8 not in kinds


def test_percent_columns_only_for_fractions():
    assert F.percent_columns(ROWS, F.layout(ROWS)) == {5: [3]}           # Chances : oui ; Pts FG%, Taux %, FG% 53,6 : non


def test_requests_reset_then_style():
    reqs = F.requests(7, ROWS, first_row=40, width=6, highlight="Commish")
    reset = reqs[0]["repeatCell"]
    assert reset["fields"] == "userEnteredFormat" and reset["range"]["startRowIndex"] == 39
    assert reset["range"]["endRowIndex"] == 39 + len(ROWS)
    colored = [r["repeatCell"] for r in reqs[1:] if "backgroundColor" in r["repeatCell"]["cell"]["userEnteredFormat"]]
    rows_bg = {(c["range"]["startRowIndex"] - 39, c["range"]["startColumnIndex"]):
               c["cell"]["userEnteredFormat"]["backgroundColor"] for c in colored}
    assert rows_bg[(0, 0)] == F.BLUE and rows_bg[(5, 0)] == F.GREY
    assert rows_bg[(7, 0)] == F.YELLOW                                    # ma ligne
    assert rows_bg[(14, 3)] == F.COLORS["Jouer"] and rows_bg[(15, 3)] == F.COLORS["Garder le match"]
    pct = [r["repeatCell"] for r in reqs if r["repeatCell"]["fields"] == "userEnteredFormat.numberFormat"]
    assert len(pct) == 1 and pct[0]["range"]["startRowIndex"] == 39 + 6 and pct[0]["range"]["endRowIndex"] == 39 + 8


class _Ws:
    id, title = 3, "x"

    def __init__(self, fail=False):
        self.fail, self.sent = fail, None
        self.spreadsheet = self

    def batch_update(self, body):
        if self.fail:
            raise RuntimeError("quota")
        self.sent = body


def test_apply_never_blocks(caplog):
    ws = _Ws()
    F.apply(ws, ROWS)
    assert ws.sent["requests"][0]["repeatCell"]["range"]["sheetId"] == 3
    F.apply(_Ws(fail=True), ROWS)
    assert "Mise en forme de 'x' non appliquée" in caplog.text

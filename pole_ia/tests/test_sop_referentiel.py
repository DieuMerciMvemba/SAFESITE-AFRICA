"""Aller-retour règles ↔ Excel (textes inventés)."""
import json

import openpyxl

from pole_ia.sop.engine import build_session
from pole_ia.sop.referentiel import export, import_workbook
from pole_ia.tests.test_sop_engine import procedure


def test_excel_round_trip_with_hse_corrections(tmp_path):
    source = {**procedure(), "code": "T", "domaine": "essai", "source": "inventé"}
    source["etapes"][0]["texte"] = "=1+1"
    (tmp_path / "rules" / "procedures").mkdir(parents=True)
    (tmp_path / "rules" / "procedures" / "T-EXC.json").write_text(json.dumps(source), encoding="utf-8")
    assert export(tmp_path / "rules", tmp_path / "ref.xlsx") == (1, 4)

    book = openpyxl.load_workbook(tmp_path / "ref.xlsx")
    sheet = book["Etapes"]
    col = {c.value: c.column for c in sheet[1]}
    for row in range(2, 6):
        sheet.cell(row, col["validation_hse"], "OK")
    sheet.cell(3, col["point_arret"], "oui")
    sheet.cell(3, col["arret"], "avant")
    book.save(tmp_path / "ref.xlsx")

    assert import_workbook(tmp_path / "ref.xlsx", tmp_path / "out") == (1, 1)
    rules = json.loads((tmp_path / "out" / "procedures" / "T-EXC.json").read_text(encoding="utf-8"))
    session = build_session(rules, "dev", "site")
    assert session.validation_status == "valide"
    assert session.steps[0].texte == "=1+1"
    assert (session.steps[1].point_arret, session.steps[1].arret) == (True, "avant")

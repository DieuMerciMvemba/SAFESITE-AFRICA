"""Tests du générateur de règles SOP (textes inventés, sans document interne)."""
import json

import pytest

from pole_ia.sop import classify, extract
from pole_ia.sop import generate_rules as gen


def lines(*texts):
    return [{"text": t, "x0": 54, "x1": 200, "width": 612} for t in texts]


@pytest.mark.parametrize("name, expected", [
    ("WM IMS 002 - Generator Maintenance.pdf", "WM-IMS-002-OM"),
    ("WM IMS 022 - Site Fueling.pdf", "WM-IMS-022-OM"),
    ("WM IMS 022 - Earthing installation.pdf", "WM-IMS-022-TEL"),
    ("WM EPC 058 -Aerial Fiber.pdf", "WM-EPC-058-FIB"),
    ("WM EPC 059 - Tower Dismantling.pdf", "WM-EPC-059-TEL"),
])
def test_parse_name(name, expected):
    assert gen.parse_name(name)[0] == expected


def test_parse_name_rejects_other_files():
    with pytest.raises(ValueError):
        gen.parse_name("PRO 001 - Maintenance.pdf")


def test_sections_separate_steps_from_safety_and_documents():
    found = extract.sections(lines(
        "Process",
        "Ensure that all PPEs are inspected.",
        "1. Dig the hole.",
        "2. Pour the concrete",
        "into the hole.",
        "Safety Requirements: -",
        "• Gloves are mandatory.",
        "Documents to be filled: -",
        "• Daily form",
        "Pictorial Representation",
        "Figure 1",
    ))
    assert [s["texte"] for s in found["etapes"]] == ["Dig the hole.", "Pour the concrete into the hole."]
    assert found["securite"] == ["Gloves are mandatory."]
    assert found["documents_a_remplir"] == ["Daily form"]
    assert found["preambule"] == ["Ensure that all PPEs are inspected."]


def test_headings_set_the_phase():
    found = extract.sections(lines("Process", "Steps 1:", "• Call the office."))
    assert found["etapes"] == [{"texte": "Call the office.", "phase": "Steps 1"}]


@pytest.mark.parametrize("text, expected", [
    ("Excavate the trench", "camera"),
    ("Wear helmet and gloves", "camera"),
    ("Record the readings in the log book", "checklist"),
    ("Submit the work permit for approval", "checklist"),
    ("Something vague", "checklist"),
])
def test_classify_detection(text, expected):
    assert classify.classify_detection(text) == expected


def test_hold_point_and_ppe():
    assert classify.hold_point_reason("Call NOC before entering") == "autorisation"
    assert classify.hold_point_reason("Paint the wall") is None
    assert classify.detect_ppe("Porter un casque et des gants") == ["casque", "gants"]


def test_procedure_orders_steps_and_adds_harness_for_height():
    proc = gen.make_procedure("X", "X 1", "Tower climbing", "test", "x.pdf",
                              [{"texte": "Wear gloves"}, {"texte": "Call NOC"}])
    assert [s["id"] for s in proc["etapes"]] == ["X-E01", "X-E02"]
    assert "harnais" in proc["preconditions"]["epi_base"]
    assert "gants" in proc["etapes"][0]["epi_requis"]
    assert proc["etapes"][1]["point_arret"] is True


def helios_file(tmp_path, procedures):
    path = tmp_path / "helios.json"
    path.write_text(json.dumps({"source": "essai", "procedures": procedures}), encoding="utf-8")
    return path


def test_generate_writes_rules_and_index(tmp_path):
    proc = {"id": "SOP-T-01", "code": "T", "titre": "Essai", "etapes": ["Open the door"]}
    index = gen.generate(None, tmp_path / "out", helios=helios_file(tmp_path, [proc]))
    assert index["total_procedures"] == 1 and index["etapes"] == 1
    written = json.loads((tmp_path / "out" / "procedures" / "SOP-T-01.json").read_text(encoding="utf-8"))
    assert written["statut_validation"] == "a_valider"


@pytest.mark.parametrize("steps, copies", [([], 1), (["Open"], 2)])
def test_generate_rejects_empty_or_duplicate(tmp_path, steps, copies):
    proc = {"id": "SOP-T-01", "code": "T", "titre": "Essai", "etapes": steps}
    with pytest.raises(ValueError):
        gen.generate(None, tmp_path / "out", helios=helios_file(tmp_path, [proc] * copies))


def test_site_standards(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Right^Wrong"
    for _ in range(4):
        sheet.append([None])
    sheet.append([1, "Gate", "Closed gate", "- Lock the gate", None, "- No record kept"])
    sheet.append([None, None, None, "- Clean the fence", None, None])
    book.save(tmp_path / "s.xlsx")
    element = gen.site_standards(tmp_path / "s.xlsx")["elements"][0]
    assert element["id"] == "SITE-01"
    assert len(element["conforme"]) == 2 and len(element["non_conforme"]) == 1

"""Référentiel de travail en Excel, à corriger par le HSE, puis réimporté en règles.

    python -m pole_ia.sop.referentiel export --rules DOSSIER_REGLES --checklists DOSSIER_DOCX --out ref.xlsx
    python -m pole_ia.sop.referentiel import --xlsx ref.xlsx --out DOSSIER_REGLES

``--checklists`` ajoute les « Project Execution Checklist » (TEM EPC …, Word).
Le fichier Excel contient des textes internes : ne pas le commiter.
"""
import argparse
import json
import re
from pathlib import Path

from . import classify
from .generate_rules import build_index, make_procedure, write_json

PROCEDURE_COLUMNS = ["procedure_id", "code", "titre", "domaine", "source", "toolbox_meeting",
                     "epi_base", "consignes_prealables"]
STEP_COLUMNS = ["procedure_id", "ordre", "step_id", "phase", "texte", "detection", "point_arret",
                "arret", "epi_requis", "classes_vision", "validation_hse", "commentaire_hse"]
YES = {"oui", "o", "yes", "true", "1", "x"}
HEADER = re.compile(r"task description|subcontractor|ieng check", re.I)


def _list(value):
    return [v.strip() for v in str(value or "").split(";") if v.strip()]


def execution_checklist(path):
    """Lit un formulaire « TEM EPC NNN - … Execution Checklist.docx » : une ligne = une tâche."""
    import docx

    match = re.match(r"TEM EPC (\d{3})\s*-\s*(.+)", Path(path).stem)
    if not match:
        raise ValueError(f"Nom de checklist non reconnu : {path}")
    number, title = match.group(1), match.group(2).strip()
    steps, phase = [], None
    for table in docx.Document(path).tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells]
            if len(set(cells)) == 1:              # ligne fusionnée : titre de phase
                phase = cells[0] or phase
                continue
            text = cells[1] if len(cells) > 1 else ""
            if len(text) > 8 and not HEADER.search(text) and text != cells[0]:
                steps.append({"texte": " ".join(text.split()), "phase": phase})
    if not steps:
        return None
    procedure = make_procedure(f"TEM-EPC-{number}", f"TEM EPC {number}", title,
                               "Checklists d'exécution", Path(path).name, steps)
    for step in procedure["etapes"]:              # formulaire signé : rien n'est validé à l'image
        step.update(detection="checklist", point_arret=False, motif_point_arret=None)
    return procedure


def export(rules_dir, out, checklists=None):
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill

    rules = Path(rules_dir)
    procedures = [json.loads(p.read_text(encoding="utf-8"))
                  for p in sorted((rules / "procedures").glob("*.json"))]
    seen = set()
    for path in sorted(Path(checklists).rglob("TEM EPC *Execution Checklist*.docx")) if checklists else []:
        procedure = execution_checklist(path)
        if procedure and procedure["id"] not in seen:      # le même formulaire existe dans deux zips
            seen.add(procedure["id"])
            procedures.append(procedure)

    book = openpyxl.Workbook()
    notice = book.active
    notice.title = "Lisez-moi"
    for line in (
            "Référentiel de travail SafeSite : brouillon généré automatiquement, à valider par le HSE.",
            "Ce n'est pas le référentiel validé Referentiel_SOP_WM_SafeSite_v1.1.",
            "Onglet Etapes : corriger detection (camera / checklist), point_arret (oui / non),",
            "arret (avant / apres), puis écrire ok dans validation_hse.",
            "Une procédure devient « valide » quand toutes ses étapes sont à ok.",
            "Ne pas modifier procedure_id ni step_id."):
        notice.append([line])
    notice.column_dimensions["A"].width = 100

    proc_sheet = book.create_sheet("Procedures")
    step_sheet = book.create_sheet("Etapes")
    proc_sheet.append(PROCEDURE_COLUMNS)
    step_sheet.append(STEP_COLUMNS)
    for p in procedures:
        pre = p.get("preconditions", {})
        proc_sheet.append([p["id"], p["code"], p["titre"], p["domaine"], p["source"],
                           "oui" if pre.get("toolbox_meeting") else "non",
                           "; ".join(pre.get("epi_base", [])),
                           "\n".join(pre.get("consignes_prealables", []))])
        for s in p["etapes"]:
            step_sheet.append([p["id"], s["ordre"], s["id"], s.get("phase"), s["texte"], s["detection"],
                               "oui" if s["point_arret"] else "non", s.get("arret", "apres"),
                               "; ".join(s["epi_requis"]), "; ".join(s.get("classes_vision", [])),
                               None, None])
    classes = book.create_sheet("Classes_Vision")
    classes.append(["classe", "description", "priorite (1-3)", "images_disponibles", "step_id concernés"])
    site = rules / "site_standards.json"
    if site.is_file():
        sheet = book.create_sheet("Site_14_points")
        sheet.append(["id", "element", "standard", "conforme", "non_conforme"])
        for e in json.loads(site.read_text(encoding="utf-8"))["elements"]:
            sheet.append([e["id"], e["element"], e["standard"],
                          "\n".join(x["texte"] for x in e["conforme"]),
                          "\n".join(x["texte"] for x in e["non_conforme"])])

    widths = {"Procedures": [20, 14, 45, 26, 45, 16, 45, 70],
              "Etapes": [20, 7, 24, 24, 90, 12, 12, 8, 40, 25, 15, 35],
              "Classes_Vision": [25, 50, 15, 20, 40], "Site_14_points": [10, 30, 50, 60, 60]}
    for sheet in book.worksheets[1:]:
        for index, width in enumerate(widths[sheet.title]):
            sheet.column_dimensions[openpyxl.utils.get_column_letter(index + 1)].width = width
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="1F4E78")
        for row in sheet.iter_rows(min_row=2):
            for cell in row:
                cell.alignment = Alignment(wrap_text=True, vertical="top")
                if cell.data_type == "f":         # un texte commençant par « = » reste du texte
                    cell.data_type = "s"
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
    book.save(out)
    return len(procedures), step_sheet.max_row - 1


def _rows(sheet):
    rows = sheet.iter_rows(values_only=True)
    header = next(rows)
    return [dict(zip(header, row)) for row in rows if any(v is not None for v in row)]


def import_workbook(xlsx, out_dir):
    import openpyxl

    book = openpyxl.load_workbook(xlsx, data_only=True)
    steps = {}
    for row in _rows(book["Etapes"]):
        steps.setdefault(row["procedure_id"], []).append(row)
    procedures = []
    for row in _rows(book["Procedures"]):
        pid = row["procedure_id"]
        if not re.fullmatch(r"[A-Za-z0-9_-]+", str(pid)) or pid not in steps:
            raise ValueError(f"Procédure sans étape ou identifiant invalide : {pid}")
        etapes = []
        for s in sorted(steps[pid], key=lambda s: int(s["ordre"])):
            detection = str(s["detection"]).strip().lower()
            arret = str(s.get("arret") or "apres").strip().lower()
            if detection not in ("camera", "checklist") or arret not in ("avant", "apres"):
                raise ValueError(f"{s['step_id']} : detection={detection!r}, arret={arret!r}")
            hold = str(s["point_arret"]).strip().lower() in YES
            etapes.append({"id": s["step_id"], "ordre": int(s["ordre"]), "phase": s.get("phase"),
                           "texte": s["texte"], "epi_requis": _list(s.get("epi_requis")),
                           "point_arret": hold, "motif_point_arret": "referentiel" if hold else None,
                           "arret": arret, "detection": detection,
                           "couverture_modele_actuel": classify.current_model_coverage(str(s["texte"])),
                           "classes_vision": _list(s.get("classes_vision"))})
        validated = all(str(s.get("validation_hse") or "").strip().lower() == "ok" for s in steps[pid])
        notes = [line for line in str(row.get("consignes_prealables") or "").splitlines() if line.strip()]
        procedures.append({
            "version_schema": "1.0", "id": pid, "code": row["code"], "titre": row["titre"],
            "domaine": row["domaine"], "source": row["source"],
            "statut_validation": "valide" if validated else "a_valider",
            "methode_classification": "referentiel_excel",
            "preconditions": {"epi_base": _list(row.get("epi_base")),
                              "toolbox_meeting": str(row["toolbox_meeting"]).strip().lower() in YES,
                              "consignes_prealables": notes},
            "etapes": etapes})
    out = Path(out_dir)
    (out / "procedures").mkdir(parents=True, exist_ok=True)
    for procedure in procedures:
        write_json(out / "procedures" / f"{procedure['id']}.json", procedure)
    write_json(out / "index.json", build_index(procedures))
    return len(procedures), sum(p["statut_validation"] == "valide" for p in procedures)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    exp = sub.add_parser("export")
    exp.add_argument("--rules", required=True)
    exp.add_argument("--checklists")
    exp.add_argument("--out", required=True)
    imp = sub.add_parser("import")
    imp.add_argument("--xlsx", required=True)
    imp.add_argument("--out", required=True)
    args = parser.parse_args()
    if args.command == "export":
        procedures, steps = export(args.rules, args.out, args.checklists)
        print(f"{procedures} procédures, {steps} étapes → {args.out}")
    else:
        procedures, validated = import_workbook(args.xlsx, args.out)
        print(f"{procedures} procédures importées, dont {validated} validées")


if __name__ == "__main__":
    main()

"""Génère un fichier de règles JSON par procédure.

Usage (depuis la racine du dépôt) :
    python -m pole_ia.sop.generate_rules --wm DOSSIER_PDF --helios helios.json \
        --excel "PERFECT SITE RULEs v.9.xlsx" --out DOSSIER_SORTIE

Les sources et les règles générées sont des documents internes : ne pas les
commiter dans le dépôt public.
"""
import argparse
import json
import re
from pathlib import Path

from . import classify, extract

SCHEMA_VERSION = "1.0"
BASE_PPE = ["casque", "gilet_haute_visibilite", "chaussures_securite"]
DOMAINS = {"O&M": "WM IENG O&M", "TELECOM": "WM IENG E&C Télécom", "FIBRE": "WM IENG E&C Fibre"}
NAME = re.compile(r"^WM\s+(EPC|IMS)\s+(\d{3})\s*-\s*(.+)$", re.I)


def parse_name(filename):
    """« WM IMS 021 - Excavation » -> (identifiant, code, titre, domaine)."""
    match = NAME.match(Path(filename).stem.strip())
    if not match:
        raise ValueError(f"Nom de Work Methodology non reconnu : {filename}")
    family, number, title = match.group(1).upper(), int(match.group(2)), match.group(3)
    if family == "EPC":
        domain = "FIBRE" if number <= 58 else "TELECOM"
    else:
        # IMS 019 à 022 existent deux fois (O&M et Télécom) : le titre tranche.
        om_titles = ("ats", "commercial power", "external alarms", "site fueling")
        is_om = number <= 18 or any(t in title.lower() for t in om_titles)
        domain = "O&M" if is_om else "TELECOM"
    slug = {"O&M": "OM", "TELECOM": "TEL", "FIBRE": "FIB"}[domain]
    title = re.sub(r"\s+", " ", title).strip()
    return f"WM-{family}-{number:03d}-{slug}", f"WM {family} {number:03d}", title, domain


def make_step(proc_id, order, text, phase=None, proc_ppe=()):
    detection = classify.classify_detection(text)
    reason = classify.hold_point_reason(text)
    ppe = list(proc_ppe)
    ppe += [p for p in classify.detect_ppe(text) if p not in ppe]
    return {
        "id": f"{proc_id}-E{order:02d}",
        "ordre": order,
        "phase": phase,
        "texte": text,
        "epi_requis": ppe,
        "point_arret": reason is not None,
        "motif_point_arret": reason,
        "detection": detection,
        "couverture_modele_actuel": classify.current_model_coverage(text),
        "classes_vision": [],
    }


def make_procedure(proc_id, code, title, domain, source, steps, context=(), extra=None, preamble=()):
    """Assemble une procédure. `steps` : liste de {texte, phase}."""
    cited = classify.detect_ppe(" ".join(list(context) + [s["texte"] for s in steps]))
    required = BASE_PPE + (["harnais"] if re.search(r"height|climb|tower|pole", title, re.I) else [])
    procedure = {
        "version_schema": SCHEMA_VERSION,
        "id": proc_id,
        "code": code,
        "titre": title,
        "domaine": domain,
        "source": source,
        "statut_validation": "a_valider",
        "methode_classification": "heuristique_mots_cles",
        "preconditions": {
            "epi_base": required,
            "epi_cites_dans_le_document": cited,
            "toolbox_meeting": any("toolbox" in c.lower()
                                   for c in list(context) + [s["texte"] for s in steps]),
            "consignes_prealables": list(preamble),
        },
        "etapes": [make_step(proc_id, i, s["texte"], s.get("phase"), required)
                   for i, s in enumerate(steps, 1)],
    }
    procedure.update(extra or {})
    return procedure


def from_pdf(path):
    proc_id, code, title, domain = parse_name(path.name)
    found = extract.sections(extract.pdf_lines(path))
    context = found["preambule"] + found["securite"]
    extra = {k: found[k] for k in ("securite", "points_techniques", "documents_a_consulter",
                                   "documents_a_remplir", "outils")}
    return make_procedure(proc_id, code, title, DOMAINS[domain], path.name,
                          found["etapes"], context, extra, found["preambule"])


def from_helios(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return [make_procedure(p["id"], p["code"], p["titre"], "SOP Helios", data["source"],
                           [{"texte": t, "phase": None} for t in p["etapes"]],
                           p.get("securite", []), {"securite": p.get("securite", [])})
            for p in data["procedures"]]


def site_standards(path):
    """Grille « Perfect Site » : 14 éléments, bon / mauvais exemple."""
    import openpyxl

    sheet = openpyxl.load_workbook(path, data_only=True)["Right^Wrong"]
    elements, current = [], None
    for row in sheet.iter_rows(min_row=5, max_col=6, values_only=True):
        number, name, standard, right, _, wrong = row
        if isinstance(number, int):
            current = {"id": f"SITE-{number:02d}", "element": name.strip(),
                       "standard": standard.strip(), "conforme": [], "non_conforme": []}
            elements.append(current)
        if current is None:
            continue
        for key, cell in (("conforme", right), ("non_conforme", wrong)):
            if cell:
                text = cell.strip().lstrip("-").strip()
                current[key].append({"texte": text, "detection": classify.classify_detection(text)})
    return {"version_schema": SCHEMA_VERSION, "source": Path(path).name, "elements": elements}


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def build_index(procedures):
    rows = []
    for p in procedures:
        steps = p["etapes"]
        rows.append({
            "id": p["id"], "titre": p["titre"], "domaine": p["domaine"], "etapes": len(steps),
            "camera": sum(s["detection"] == "camera" for s in steps),
            "checklist": sum(s["detection"] == "checklist" for s in steps),
            "points_arret": sum(s["point_arret"] for s in steps),
        })
    totals = {k: sum(r[k] for r in rows) for k in ("etapes", "camera", "checklist", "points_arret")}
    return {"version_schema": SCHEMA_VERSION, "total_procedures": len(rows), **totals,
            "procedures": rows}


def generate(wm_dir, out_dir, helios=None, excel=None):
    out = Path(out_dir)
    (out / "procedures").mkdir(parents=True, exist_ok=True)
    pdfs = sorted(Path(wm_dir).rglob("WM *.pdf")) if wm_dir else []
    procedures = [from_pdf(p) for p in pdfs]
    if helios:
        procedures += from_helios(helios)
    seen = set()
    for procedure in procedures:
        if procedure["id"] in seen:
            raise ValueError(f"Identifiant en double : {procedure['id']}")
        if not procedure["etapes"]:
            raise ValueError(f"Aucune étape extraite : {procedure['source']}")
        seen.add(procedure["id"])
        write_json(out / "procedures" / f"{procedure['id']}.json", procedure)
    index = build_index(procedures)
    write_json(out / "index.json", index)
    if excel:
        write_json(out / "site_standards.json", site_standards(excel))
    return index


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--wm", help="dossier contenant les PDF « WM … » (récursif)")
    parser.add_argument("--helios", help="JSON des checklists SOP Helios")
    parser.add_argument("--excel", help="PERFECT SITE RULEs (.xlsx)")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    index = generate(args.wm, args.out, args.helios, args.excel)
    print(f"{index['total_procedures']} procédures, {index['etapes']} étapes "
          f"({index['camera']} caméra, {index['checklist']} checklist), "
          f"{index['points_arret']} points d'arrêt")


if __name__ == "__main__":
    main()

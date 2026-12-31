"""Découpe les Work Methodologies (PDF) en sections et étapes."""
import re

NOISE = re.compile(
    r"^(i ?eng(ineering)?( group)?|work methodologies|ref\.?\s*:.*|this document is the property.*)$",
    re.I,
)
MARKER = re.compile(r"^(\d{1,2}\s*[.)](?!\d)|[•▪➢✓\uf0b7\uf0a7\uf0d8\-–]|o(?=\s)|[ivx]{1,4}\.(?=\s)|[a-z]\))\s*")
IGNORED, DOCS_REVIEW, DOCS_FILL, TOOLS, SAFETY, TECH = (
    "ignore", "documents_a_consulter", "documents_a_remplir", "outils", "securite", "points_techniques",
)
# (motif de titre, type de section)
HEADINGS = [
    (r"documents? to review", DOCS_REVIEW),
    (r"documents? to be filled", DOCS_FILL),
    (r"installation tools|tools required", TOOLS),
    (r"safety requirements?|qhse requirements?|ehs requirements?", SAFETY),
    (r"man ?power( remarks?| guidelines?)?", IGNORED),
    (r"key technical points?", TECH),
]


def pdf_lines(path):
    """Lignes du PDF avec leur position (pdfplumber est requis ici seulement)."""
    import pdfplumber

    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            for line in page.extract_text_lines():
                yield {"text": line["text"].strip(), "x0": line["x0"], "x1": line["x1"],
                       "width": page.width}


def body(lines):
    """Garde la partie « procédure » du document, sans en-têtes ni images."""
    lines = [l for l in lines if l["text"] and not NOISE.match(l["text"])]
    texts = [l["text"].lower() for l in lines]
    if "procedure description" in texts:  # format EPC
        start = len(texts) - 1 - texts[::-1].index("procedure description") + 1
    else:  # format IMS : la procédure suit « Process »
        start = texts.index("process") + 1 if "process" in texts else 0
    out = []
    for line in lines[start:]:
        if line["text"].lower().startswith("pictorial representation"):
            break
        out.append(line)
    return out


def _heading(text):
    bare = MARKER.sub("", text).strip()
    for pattern, kind in HEADINGS:
        if re.match(rf"(?:{pattern})[\s:\-–]*$", bare, re.I):
            return kind, bare.rstrip(" :-–")
    if len(bare) <= 70 and re.search(r"[-–]\s*(daily|weekly|monthly|quarterly|annual(ly)?|bi-?annual(ly)?|yearly)$", bare, re.I):
        return "etapes", bare
    # Sous-titre libre : « Installation Process: », « Steps 1: », « Dismantling Phase »
    if len(bare) <= 70 and (bare.endswith(":") or re.search(r"\bphase$|^after dismantling$", bare, re.I)):
        return "etapes", bare.rstrip(" :")
    return None


def items(lines):
    """Regroupe les lignes en éléments (puce + lignes de continuation)."""
    out, current = [], None
    for line in lines:
        text = line["text"]
        # « 2. ▪ texte » : le numéro de rubrique précède la puce.
        text = re.sub(r"^\d\s*\.\s*(?=[•▪])", "", text)
        text = re.sub(r"^\d\s*\.\s*$", "", text)
        if not text:
            continue
        head = _heading(text)
        if head:
            out.append({"heading": head})
            current = None
            continue
        marker = MARKER.match(text)
        if current is not None and not marker:
            indented = current["marked"] and line["x0"] > current["x0"] + 5
            wrapped = current["x1"] > 0.82 * line["width"] and (
                text[0].islower() or not current["text"].endswith((".", ":", ";"))
            )
            # Une ligne sans puce qui commence en minuscule prolonge la précédente.
            if indented or wrapped or text[0].islower():
                current["text"] += " " + text
                current["x1"] = line["x1"]
                continue
        stripped = text[marker.end():] if marker else text
        current = {"text": stripped.strip(), "x0": line["x0"], "x1": line["x1"], "marked": bool(marker)}
        out.append(current)
    return out


def sections(lines):
    """Répartit les éléments entre étapes, sécurité, documents, outils, etc."""
    result = {k: [] for k in ("etapes", DOCS_REVIEW, DOCS_FILL, TOOLS, SAFETY, TECH, "preambule")}
    kind, phase = "etapes", None
    for item in items(body(lines)):
        if "heading" in item:
            kind, title = item["heading"]
            phase = title if kind == "etapes" else None
            continue
        text = re.sub(r"\s+", " ", item["text"]).strip()
        if len(text) < 4 or re.match(r"^\(?refer to", text, re.I):
            continue
        if re.match(r"^(before entering the site|ensure that all ppes? are|before starting, ensure that manual)", text, re.I):
            result["preambule"].append(text)
        elif kind == "etapes":
            result["etapes"].append({"texte": text, "phase": phase})
        elif kind != IGNORED:
            result[kind].append(text)
    return result

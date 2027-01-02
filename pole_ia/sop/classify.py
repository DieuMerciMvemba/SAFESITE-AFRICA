"""Heuristiques : détection caméra / checklist, points d'arrêt, EPI.

Ce sont des règles par mots-clés (anglais et français), à valider par le HSE.
"""
import re
import unicodedata


def _norm(text):
    text = unicodedata.normalize("NFKD", text.lower().replace("’", "'"))
    return "".join(c for c in text if not unicodedata.combining(c))


def _rx(words):
    return re.compile(r"\b(?:" + "|".join(words) + r")")


# Preuve administrative, mesure ou communication : non visible à l'image.
_NON_VISUAL = _rx([
    r"call\b", r"inform", r"report", r"record", r"log ?book", r"documents?\b",
    r"fill(ed|ing)? (the|in|up|out)", r"approv", r"permit", r"certificat", r"toolbox",
    r"measur", r"test", r"readings?\b", r"configur", r"commission", r"calculat",
    r"sign\b", r"submit", r"review", r"email", r"plan(ning)?\b", r"ensure .*(available|aware)",
    r"appeler", r"signaler", r"enregistrer", r"noter\b", r"rapport", r"mesurer",
    r"noc\b", r"alarme?s?\b", r"tension\b", r"voltage",
])
# Geste ou objet observable sur une image.
_VISUAL = _rx([
    r"wear", r"harness", r"helmet", r"hard hat", r"gloves", r"goggles", r"excavat",
    r"trench", r"\bdig", r"backfill", r"compact", r"cast", r"concrete", r"formwork",
    r"rebar", r"install", r"fix", r"erect", r"assembl", r"lift", r"crane", r"climb",
    r"ascend", r"descend", r"dismantl", r"clean", r"wash", r"paint", r"spray",
    r"remov", r"replac", r"open", r"clos", r"lock", r"barricad", r"warning tape",
    r"cones?\b", r"sign(age|board)", r"lay(ing)?\b", r"duct", r"cable", r"pole",
    r"fence", r"manhole", r"splic", r"terminat", r"mount", r"antenna", r"load",
    r"unload", r"spread", r"level", r"drill", r"weld", r"nettoy", r"essuy",
    r"retirer", r"remplacer", r"portes?\b", r"cloture", r"extincteur",
    r"eclairage", r"echelle", r"tour\b", r"filtre",
])
_PPE_WORD = _rx([r"ppe", r"helmet", r"hard hat", r"vest", r"reflect", r"casque", r"gilet", r"epi\b"])

_HOLD = [
    ("autorisation", _rx([r"approv", r"permit", r"access permission", r"clearance",
                          r"autorisation", r"appeler .*noc", r"call noc"])),
    ("inspection_avant_poursuite", _rx([r"inspected (jointly|and approved)", r"shall be inspected",
                                        r"inspect .*(harness|before)", r"test .*(before|first)",
                                        r"before .*(test|inspect)"])),
    ("condition_prealable", _rx([r"before (any|start|enter|climb|begin|pour|cast|lay|back)",
                                 r"prior to", r"if not,", r"avant (de|tout|que)",
                                 r"(shall|must) not", r"do not (start|climb|enter|proceed)",
                                 r"forbidden", r"doit etre resolu"])),
    ("energie", _rx([r"power (off|down)", r"de-?energi", r"isolat", r"couper"])),
]

PPE_PATTERNS = {
    "casque": [r"helmet", r"hard ?hats?", r"casque"],
    "gilet_haute_visibilite": [r"vest\b", r"reflective", r"reflector", r"high.visibility", r"gilet"],
    "chaussures_securite": [r"safety (shoes|boots)", r"chaussures de securite"],
    "bottes": [r"gum ?boots"],
    "gants": [r"gloves?", r"gants"],
    "lunettes": [r"goggles", r"eyes? protection", r"lunettes"],
    "masque": [r"dust masks?", r"face masks?", r"masque"],
    "protection_auditive": [r"ear ?(plugs?|muffs?)"],
    "harnais": [r"harness", r"harnais", r"lanyard"],
}


def detect_ppe(text):
    normalized = _norm(text)
    return [name for name, pats in PPE_PATTERNS.items() if _rx(pats).search(normalized)]


def classify_detection(text):
    """Retourne 'camera' ou 'checklist'. Dans le doute : 'checklist'."""
    normalized = _norm(text)
    visual = len(_VISUAL.findall(normalized))
    non_visual = len(_NON_VISUAL.findall(normalized))
    return "camera" if visual > non_visual else "checklist"


def current_model_coverage(text):
    """Le modèle actuel ne voit que personne, casque et gilet."""
    return "partielle_epi" if _PPE_WORD.search(_norm(text)) else "aucune"


def hold_point_reason(text):
    normalized = _norm(text)
    for reason, pattern in _HOLD:
        if pattern.search(normalized):
            return reason
    return None

# Règles SOP / Work Methodologies

Génère un fichier de règles JSON par procédure : étapes ordonnées, points d'arrêt,
préconditions EPI et marqueur `camera` ou `checklist`.

```bash
pip install -r pole_ia/sop/requirements.txt
python -m pole_ia.sop.generate_rules \
    --wm pole_ia/sop/sources \
    --helios pole_ia/sop/sources/helios_checklists.json \
    --excel "pole_ia/sop/sources/PERFECT SITE RULEs v.9.xlsx" \
    --out pole_ia/sop/rules
```

- `--wm` : dossier des PDF `WM EPC …` et `WM IMS …` (zips décompressés).
- `--helios` : checklists de la SOP Helios, saisies en JSON
  (`{"source", "procedures": [{"id", "code", "titre", "etapes": [texte], "securite": [texte]}]}`).
- `--excel` : grille « Perfect Site », produit `site_standards.json`.

Sortie : `procedures/<id>.json`, `index.json`, `site_standards.json`.

**Les sources et les règles générées ne sont pas versionnées** : ce sont des
documents internes et ce dépôt est public.

## Format d'une étape

| champ | sens |
|---|---|
| `id`, `ordre`, `phase`, `texte` | position et libellé dans la procédure |
| `epi_requis` | EPI de base de la procédure et EPI cités dans l'étape |
| `point_arret`, `motif_point_arret` | ne pas continuer sans validation |
| `detection` | `camera` (visible à l'image) ou `checklist` (déclaration, document, mesure) |
| `couverture_modele_actuel` | `partielle_epi` si le modèle actuel (personne, casque, gilet) aide |
| `classes_vision` | vide, à remplir avec la liste de classes validée |

## Limites

- Le découpage en étapes et les marqueurs viennent d'heuristiques
  (`extract.py`, `classify.py`). Chaque procédure porte `statut_validation: a_valider`.
- Les totaux diffèrent du référentiel `Referentiel_SOP_WM_SafeSite_v1.1`, qui
  n'est pas encore branché.
- « camera » signifie observable, pas détecté : la plupart des étapes demandent
  de nouvelles classes.
- Le harnais est ajouté aux EPI de base quand le titre évoque la hauteur, la
  montée, la tour ou un poteau.

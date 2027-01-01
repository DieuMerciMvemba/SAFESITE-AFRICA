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

## Moteur de séquence

`engine.py` suit une procédure étape par étape, `manager.py` garde les sessions sur
disque, `service/sop_api.py` les expose sous `/api/v1/ia/sop`.

```
préconditions → étape 1 → étape 2 → … → terminée
                   point d'arrêt : un superviseur valide avant la suite
```

| Situation | Effet | Événement (niveau) |
|---|---|---|
| Étape déclarée dans le désordre ou avant les préconditions | refusée | `step_out_of_order` (HIGH), avec `etapes_sautees` |
| Étape suivante tentée pendant un point d'arrêt | refusée | `hold_point_violation` (CRITICAL) |
| Casque ou gilet vu manquant sur 3 images | procédure suspendue | `ppe_violation` (HIGH) |
| Étape inutile sur ce chantier | dispense motivée du superviseur, jamais sur un point d'arrêt | `step_waived` (MEDIUM) |

- Une étape `checklist` n'est validée que par un humain.
- Une étape `camera` peut aussi l'être à la main : **le modèle actuel ne reconnaît
  aucune activité**. `observe_step()` est prêt pour un futur classifieur, rien ne
  l'appelle aujourd'hui. Seuls le casque et le gilet sont vus par la caméra.
- Un EPI non visible (`unknown`) n'est jamais traité comme manquant.
- La suspension pour EPI suit les images analysées par `/analyze` et le flux caméra.
  Les images d'une série doivent être espacées de moins de 5 s
  (`sop.engine.time_window_seconds`).
- Les scores de risque sont provisoires (`sop.engine.risk` dans `ia_service.json`).
- Les événements partent vers `POST /api/v1/sop/events` (module
  `integration/backend_sop/`). Tant que le Backend ne l'a pas, ils restent en attente.

Corriger une règle générée sans la modifier : `pole_ia/sop/profiles/<id>.json`

```json
{"etapes": {"<id-etape>": {"detection": "checklist", "point_arret": true, "arret": "avant"}}}
```

`arret` vaut `apres` (défaut : l'étape attend la validation) ou `avant`
(validation requise pour la commencer).

### Essai

```bash
export SAFESITE_SOP_SUPERVISOR_KEY=choisir-une-cle
python -m pole_ia.service.server

curl -X POST http://localhost:5001/api/v1/ia/sop/sessions -H "Content-Type: application/json" \
  -d '{"procedure_id":"<id-procedure>","device_id":"safesite-device-001","actor_id":"ouvrier-1"}'

curl -X POST http://localhost:5001/api/v1/ia/sop/sessions/<session_id>/actions \
  -H "Content-Type: application/json" \
  -d '{"action":"confirm_precondition","precondition":"toolbox_meeting","actor_id":"ouvrier-1"}'
```

Actions : `confirm_precondition`, `report_step`, et pour le superviseur `approve`,
`reject`, `waive`, `abort`.

## Liaison avec le Dashboard (`service/device_agent.py`)

Démarre avec le service dès que `SAFESITE_DEVICE_ID` et `SAFESITE_DEVICE_SECRET` sont
configurés : présence du Pi, commandes (test d'alerte, décision superviseur SOP) et
images de la caméra quand le Dashboard l'active.

Configuration obligatoire avec le backend réel :

- enregistrer le Pi dans le backend et reprendre son identifiant et son secret ;
- `SAFESITE_SITE_ID` = UUID du chantier de ce Pi, sinon les incidents sont refusés ;
- `SAFESITE_BACKEND_URL` = `http://<adresse du backend>:3001/api/v1`.


## Référentiel de travail en Excel

```bash
python -m pole_ia.sop.referentiel export --rules pole_ia/sop/rules \
    --checklists pole_ia/sop/sources --out pole_ia/sop/sources/referentiel.xlsx
# le HSE corrige l'onglet Etapes et écrit « ok » dans validation_hse
python -m pole_ia.sop.referentiel import --xlsx pole_ia/sop/sources/referentiel.xlsx --out pole_ia/sop/rules
```

L'export ajoute les formulaires « Project Execution Checklist » (étapes à cocher par un
humain). L'import produit les règles lues par le moteur. Le fichier Excel reste hors du dépôt.

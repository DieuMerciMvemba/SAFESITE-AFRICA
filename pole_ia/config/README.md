# Configuration HSE & Paramètres (`pole_ia/config`)

Ces fichiers JSON **séparent la politique de sécurité du code** : on ajuste une règle,
un seuil ou une zone sans modifier le pipeline ni réentraîner le modèle.

| Fichier | Lu par | Contenu | Référence |
|---|---|---|---|
| `local_rules.json` | `core/rule_engine.py` | Règles HSE : conditions `all`/`any`/`not`, exceptions, confirmation temporelle, type d'incident, risque de base | Document 07 |
| `risk_config.json` | `core/risk_engine.py` | Seuils INFO/MEDIUM/HIGH/CRITICAL, modificateurs de zone, d'activité, de durée, multi-dangers, confiance de décision | Document 08, contrat §5.3 |
| `alert_config.json` | `core/alert_engine.py` | Canaux par niveau, canaux disponibles, fenêtre de déduplication | Document 09, contrat §8 |
| `ia_service.json` | `service/server.py` | Port, modèle utilisé, URL du backend, file hors ligne, alerte directe IoT, buzzer | Contrat §6, §8.5, §9 |
| `site_zones.json` | `pipeline.py` | Site, zones, EPI obligatoires par zone, polygones de zones interdites (coordonnées 0-1), dispositif → zone | Document 07 §21 |

## Règles actives (v1.1)

| rule_id | incident_type | Base | Confirmation |
|---|---|---|---|
| `HSE-ENV-001` | `fire_smoke` | 90 | immédiate (≥ 0,80) — en attente des classes feu/fumée dans le modèle |
| `HSE-ZONE-001` | `restricted_zone_entry` | 70 | 2 images / 5 s |
| `HSE-PPE-001` | `missing_helmet` | 60 | 3 images / 5 s, confiance ≥ 0,60 |
| `HSE-PPE-002` | `missing_safety_vest` | 50 | 3 images / 5 s, confiance ≥ 0,60 |
| `HSE-HOLE-001` | `unprotected_hole` | 65 | 3 images / 10 s — attend les classes hole / barrier |
| `HSE-HEIGHT-001` | `dangerous_work_at_height` | 80 | 2 images / 5 s — attend ladder / scaffold / harness |
| `HSE-HEIGHT-002` | `dangerous_work_at_height` | 60 | harnais non vérifiable → **vérification humaine** (tableau de bord, pas d'alarme) |

> Le Document 07 propose `minimum_confidence = 0.75`. Le modèle baseline sort ses indices
> « tête nue » / « sans gilet » entre 0,5 et 0,85 : le seuil est fixé à 0,60 pour le MVP,
> à recalibrer pendant la campagne de validation (Document 10).

## Indicateurs disponibles pour les conditions

`PERSON_PRESENT`, `HEAD_VISIBLE`, `TORSO_VISIBLE`, `PERSON_TOO_SMALL`, `LOW_VISIBILITY`,
`HELMET_ASSOCIATED`, `NO_HELMET_ASSOCIATED`, `HELMET_UNKNOWN`, `HELMET_REQUIRED`,
`SAFETY_VEST_ASSOCIATED`, `NO_SAFETY_VEST_ASSOCIATED`, `SAFETY_VEST_UNKNOWN`, `SAFETY_VEST_REQUIRED`,
`PERSON_IN_RESTRICTED_ZONE`, `PERSON_NEAR_VEHICLE`, `PERSON_NEAR_FIRE`, `PERSON_NEAR_HOLE`,
`WORKING_AT_HEIGHT`, `HARNESS_ASSOCIATED`, `NO_HARNESS_ASSOCIATED`, `HARNESS_UNKNOWN`, `HARNESS_REQUIRED`,
`FIRE_DETECTED`, `SMOKE_DETECTED`, `HOLE_DETECTED`, `UNPROTECTED_HOLE`, `SCENE_<LABEL>` (analyse CLIP).

Option de règle `"verification_only": true` : l'incident est créé mais signalé pour vérification
humaine (canal `dashboard` uniquement).

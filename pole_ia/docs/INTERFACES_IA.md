# Interfaces du pôle IA — pour les pôles IoT et Fullstack

Référence : contrat **SAFESITE-INT-001 v1.0**. Ce document décrit ce que le pôle IA
expose et ce qu'il envoie. Les formats JSON Détection / Incident / Alerte sont
exactement ceux du contrat (sections 4, 5 et 8.3) et sont validés par
`pole_ia/core/contracts.py` avant tout envoi.

## 1. Vue d'ensemble

```
Dispositif IoT ──(1) POST /api/v1/images──────────────▶ Backend Fullstack (:5000)
      │                                                         ▲
      └──(2) POST /api/v1/ia/analyze ──▶ Service IA (:5001) ──(3)┘ POST /detections
                 ◀── décision + local_alert ──┘                     POST /incidents
                                                                     POST /alerts
```

* (1) est facultatif : si le dispositif dépose d'abord l'image au backend, il passe ensuite
  `storage_uri` au service IA, qui lit l'image dans le dossier partagé (`storage_root`).
* (2) renvoie **immédiatement** la décision d'alerte. Le dispositif peut vibrer sans attendre
  le backend : c'est ce qui garantit l'alerte locale hors ligne (contrat §8.5, §9.1).
* (3) est fait en tâche de fond, avec conservation locale et renvoi automatique.

## 2. Service IA — `http://<IP_PI>:5001/api/v1/ia`

### POST `/analyze`

**multipart/form-data** (recommandé pour l'IoT) :

| Champ | Obligatoire | Description |
|---|---|---|
| `image` | oui | fichier JPEG ou PNG (≤ 10 Mo) |
| `image_id` | oui | UUID créé par le dispositif |
| `device_id` | oui | identifiant stable du dispositif (doit être déclaré dans `known_devices`) |
| `captured_at` | oui | ISO 8601 UTC, ex. `2026-10-11T14:29:59Z` |
| `storage_uri` | non | référence backend de l'image si elle y a été déposée |
| `zone_id` | non | force la zone (sinon zone associée au dispositif dans `site_zones.json`) |

**application/json** : mêmes champs, avec `image_base64` **ou** `storage_uri` à la place du fichier.

**Réponse 200** (extrait) :

```json
{
  "success": true,
  "detection_id": "…", "image_id": "…", "device_id": "safesite-device-001",
  "processing_status": "completed",
  "inference_time_ms": 24, "processing_time_ms": 36,
  "incident_created": true,
  "incidents": [{"incident_id": "…", "incident_type": "missing_helmet",
                 "risk": {"score": 75, "level": "CRITICAL", "rule_id": "HSE-PPE-001", "rule_version": "1.0"},
                 "new": true}],
  "alerts": [{"alert_id": "…", "incident_id": "…", "priority": "CRITICAL",
              "channels": ["local_vibration", "local_sound", "supervisor_notification", "dashboard"],
              "message": "Risque critique détecté : absence de casque de sécurité."}],
  "local_alert": {"required": true, "vibration": true, "sound": true, "priority": "CRITICAL",
                  "message": "Risque critique détecté : absence de casque de sécurité."},
  "warnings": [],
  "delivery": "queued",
  "detection": { … JSON Détection complet du contrat … }
}
```

👉 **Pour le pôle IoT** : lire seulement `local_alert`. Si `required` est vrai, déclencher la
vibration (et le son si `sound`). Une alerte n'est émise qu'**une fois par incident** : les images
suivantes du même danger mettent l'incident à jour sans renvoyer d'alerte (contrat §8.6).

**Erreurs** (format standard du contrat §10) :

| HTTP | `error.code` | Cas |
|---|---|---|
| 400 | `INVALID_PAYLOAD` | champ manquant, `image_id` non UUID, date non ISO |
| 403 | `FORBIDDEN_PATH` | `storage_uri` hors du dossier de stockage |
| 404 | `IMAGE_NOT_FOUND` | `storage_uri` introuvable |
| 413 | `FILE_TOO_LARGE` | image trop lourde |
| 415 | `UNSUPPORTED_MEDIA_TYPE` | ni JPEG ni PNG |
| 422 | `UNKNOWN_DEVICE` | `device_id` non déclaré |
| 422 | `IMAGE_DECODE_FAILED` | fichier corrompu : une détection `failed` est quand même enregistrée |

**Avertissements** (`warnings`, la requête réussit quand même) : `captured_at_dans_le_futur`
(horloge du dispositif), `captured_at_ancien`, `resolution_faible`, `qualite_image:too_dark`,
`overexposed`, `blurry`.

### GET `/health`
État du modèle, du backend (`online`, `last_error`), objets en attente, et état système
(`rss_mb`, `cpu_percent`, `temperature_c`, `throttled`, `disk_free_mb`).

### POST `/sync` — GET `/outbox`
Force l'envoi des objets en attente / compte les objets `pending`, `synced`, `rejected`.

### Flux caméra — `/camera/*` (activation / désactivation, suivi image par image)

Le service peut lire lui-même une caméra et analyser une image toutes les `interval_seconds`.
Chaque image passe par le même pipeline que `/analyze` (règles, risque, incidents, alertes,
envoi au backend et file hors ligne). Les 50 dernières images annotées restent consultables.

| Méthode | Chemin | Rôle |
|---|---|---|
| POST | `/camera/start` | Active le flux. Corps JSON : `source`, `device_id`, `interval_seconds`, `zone_id`, `loop` (tous facultatifs) |
| POST | `/camera/stop` | Désactive le flux |
| GET | `/camera/status` | État (`running`, `state`, images traitées, incidents, alertes, temps moyen, dernière image) |
| GET | `/camera/frames?limit=20&only_incidents=1` | Dernières images analysées (la plus récente d'abord) |
| GET | `/camera/frames/<frame_id>.jpg` | Image annotée (boîtes, état casque/gilet, incidents) |
| GET | `/camera/latest.jpg` | Dernière image annotée |
| GET | `/camera/stream` | Flux MJPEG continu, à mettre dans `<img src="…/camera/stream">` |
| GET | `/camera/viewer` | Page de suivi prête à l'emploi (bouton Activer / Désactiver, image en direct, liste des images) |

Valeurs de `source` : `0` (webcam USB ou caméra du Pi), `http://<ip>:81/stream` (ESP32-CAM),
`rtsp://…`, un fichier vidéo (`.mp4`, `.avi`…) ou un dossier d'images (simulation).
Une source invalide renvoie `400 CAMERA_SOURCE_ERROR`, un dispositif non déclaré `422 UNKNOWN_DEVICE`.
Si le flux réseau se coupe, le service passe en `reconnecting` et réessaie toutes les 2 s.

Exemple d'élément de `/camera/frames` :

```json
{
  "frame_id": "c6886db1-…", "index": 17, "captured_at": "2026-11-25T17:09:15Z",
  "device_id": "safesite-device-001", "processing_status": "completed",
  "inference_time_ms": 24, "processing_time_ms": 34,
  "objects": {"person": 4, "helmet": 3, "no_helmet": 1},
  "incidents": [{"incident_id": "…", "incident_type": "missing_helmet", "score": 75, "level": "CRITICAL", "new": false}],
  "alerts": [], "local_alert": {"required": false, "vibration": false, "sound": false, "priority": null},
  "evidence_uri": "images/2026/11/25/c6886db1-….jpg", "detection_id": "…",
  "image_url": "/api/v1/ia/camera/frames/c6886db1-….jpg"
}
```

Preuves : une image n'est gardée dans `storage/images/AAAA/MM/JJ/<image_id>.jpg` (contrat §7.2)
que si elle crée ou met à jour un incident (`save_all_frames: true` pour tout garder).
Configuration : section `camera` de `config/ia_service.json` ; `enabled_at_start: true` ou
`python -m pole_ia.service.server --camera 0` démarre le flux au lancement.

## 3. Ce que le pôle IA envoie au backend (pôle Fullstack)

| Ordre | Endpoint | Corps | Réponse attendue |
|---|---|---|---|
| 1 | `POST /api/v1/detections` | JSON Détection (§4) — y compris les `failed` | 200 / 201 |
| 2 | `POST /api/v1/incidents` | JSON Incident (§5) | 200 / 201 |
| 3 | `POST /api/v1/alerts` | JSON Alerte (§8.3) | 202 |

Règles de comportement à implémenter côté Fullstack :

1. **Idempotence** : le même `incident_id` peut être renvoyé (coupure réseau, ou mise à jour
   d'un incident encore ouvert : nouveau score, nouvelle preuve, nouveau `timestamp`).
   Répondre 200 et mettre à jour, jamais créer un doublon. Un `detection_id` / `alert_id`
   identique au contenu identique → 200 ; contenu différent → 409.
2. Un 4xx (sauf 408/409/429) est traité comme **refus définitif** : l'objet est mis de côté dans
   `outbox/rejected/` avec la réponse du backend, pour diagnostic.
3. Un 5xx, 408, 429 ou une erreur réseau → l'objet reste en attente et repart automatiquement
   (toutes les 15 s par défaut).
4. `risk.level` est toujours cohérent avec `risk.score` (seuils §5.3) : **ne pas le recalculer**.
5. `attributes.helmet` / `safety_vest` valent `present`, `missing` ou `unknown`.
   `unknown` ne doit jamais être affiché comme « absent ».
6. Un incident avec `alert.local_alert_required = false` et la mention « vérification humaine
   recommandée » dans `description` est un **cas incertain** : à afficher pour contrôle, sans alarme.

Un backend de test conforme est fourni : `python -m pole_ia.tools.mock_backend --port 5000`.
Il valide les JSON avec les mêmes règles et peut servir de référence de comportement.

## 4. Intégrer le service IA dans l'application Flask du Fullstack (option)

```python
from pole_ia.service.server import IAService, create_blueprint
service = IAService.from_config()            # pole_ia/config/ia_service.json
app.register_blueprint(create_blueprint(service))
```

## 5. Valeurs de référence

* Types d'incidents : `missing_helmet`, `missing_safety_vest`, `fire_smoke`, `unprotected_hole`,
  `restricted_zone_entry`, `dangerous_work_at_height`.
* Règles : `HSE-PPE-001`, `HSE-PPE-002`, `HSE-ENV-001`, `HSE-ZONE-001`, `HSE-HOLE-001`,
  `HSE-HEIGHT-001`, `HSE-HEIGHT-002` (voir `pole_ia/config/README.md`).
* Canaux par niveau (`config/alert_config.json`) : MEDIUM → `dashboard` ; HIGH → vibration +
  superviseur + dashboard ; CRITICAL → vibration + son + superviseur + dashboard.

# Pôle IA — SafeSite Africa 🦺

Bienvenue dans le dépôt officiel du **Pôle Intelligence Artificielle** du projet **SafeSite Africa**.

Ce pôle est chargé de concevoir, développer, tester et déployer l'ensemble du pipeline d'intelligence artificielle offline et edge, dédié à la détection proactive des risques **HSE** (Hygiène, Sécurité, Environnement) sur les chantiers et sites industriels en Afrique.

---

## 1. Rôle et Responsabilités (Contrat `SAFESITE-INT-001`)

Conformément au contrat technique inter-pôles, le Pôle IA assure :
1. **L'ingestion et le prétraitement des images** transmises par les dispositifs de capture (Smart Glasses / caméras d'accès gérées par le Pôle IoT).
2. **L'inférence visuelle locale (Offline / Edge)** via des modèles optimisés (YOLOv8 Nano/Small en ONNX Runtime) sur Raspberry Pi sans dépendance Internet.
3. **L'analyse spatiale contextuelle** reliant les personnes détectées à leurs Équipements de Protection Individuelle (EPI).
4. **Le moteur de règles HSE (`Local Rule Engine`)** appliquant la taxonomie et les réglementations du chantier.
5. **Le moteur de risque (`Risk Engine`)** évaluant la sévérité et calculant le score de risque officiel (0 à 100).
6. **La production des contrats JSON officiels** :
   - Schéma d'une **Détection** (`v1.0`)
   - Schéma d'un **Incident** (`v1.0`)
   - Demande d'**Alerte** locale et distante (`v1.0`)
7. **La validation métrique et terrain** (mAP, latence d'inférence < 150-200ms, taux de faux positifs).

---

## 2. Architecture de l'Espace `pole_ia`

```
pole_ia/
├── README.md                   # Présentation générale du Pôle IA (ce fichier)
├── pipeline.py                 # Point d'entrée et orchestrateur complet du pipeline IA
│
├── config/                     # Configurations des règles HSE et paramètres de risque
│   └── README.md
│
├── core/                       # Cœur algorithmique et logique métier offline
│   ├── README.md
│   ├── contracts.py            # Contrats de données stricts (Pydantic / Dataclasses)
│   ├── preprocessor.py         # Prétraitement, normalisation et vérification d'image
│   ├── detector.py             # Moteur d'inférence ONNX Runtime
│   ├── spatial.py              # Association spatiale (Personne <-> Casque / Gilet)
│   ├── rule_engine.py          # Évaluation des règles de conformité HSE
│   ├── risk_engine.py          # Calcul du score (0-100) et matrice de sévérité
│   └── alert_engine.py         # Décision des canaux d'alerte et gestion d'incidents
│
├── models/                     # Stockage des modèles finaux exportés (.onnx)
│   └── README.md
│
├── training/                   # Chaîne d'entraînement, dataset et conversion ONNX
│   ├── README.md
│   ├── data/                   # Datasets locaux (images, labels YOLO)
│   ├── weights/                # Poids pré-entraînés PyTorch (.pt)
│   └── scripts/                # Scripts de préparation, entraînement et conversion
│
└── tests/                      # Plan de validation et tests unitaires
    └── README.md
```

---

## 3. Flux de Traitement des Données (Pipeline)

```mermaid
flowchart TD
    A["Image entrante (IoT / Locale)"] --> B["core/preprocessor.py\n(Validation & Redimensionnement)"]
    B --> C["core/detector.py\n(Inférence YOLO ONNX)"]
    C --> D["core/spatial.py\n(Association Personnes <-> EPI)"]
    D --> E["core/rule_engine.py\n(Évaluation des règles HSE)"]
    E --> F["core/risk_engine.py\n(Calcul Score 0-100 & Niveau)"]
    F --> G["core/alert_engine.py\n(Génération Détection & Incident)"]
    G --> H["Contrat JSON SAFESITE-INT-001\n(Alerte locale & File d'attente Synchro)"]
```

---

## 4. Périmètre MVP (6 Cas d'Usage Prioritaires)

1. `missing_helmet` : Absence de casque de sécurité sur zone obligatoire.
2. `missing_safety_vest` : Absence de gilet haute visibilité.
3. `fire_smoke` : Détection de flammes ou de fumées anormales.
4. `unprotected_hole` : Excavation ou trou non protégé / non balisé.
5. `restricted_zone_intrusion` : Présence non autorisée en zone dangereuse / périmètre d'engin.
6. `height_hazard` : Travail en hauteur sans protection anti-chute.

---

## 5. Environnement d'Exécution

* **Environnement Conda dédié** : `learning` (`C:\Users\dM\anaconda3\envs\learning\python.exe`)
* **Python** : 3.11+
* **Runtimes clés** : `onnxruntime`, `opencv-python`, `flask`, `numpy`, `pillow`.

---

## 6. Lancer le pipeline (Sprint 1)

Depuis la racine `D:\SAFESITE_AFRICA`, avec l'environnement `learning` :

```bash
# Une image ou un dossier : JSON + image annotée à côté de chaque image
python -m pole_ia.pipeline pole_ia/test --annotate

# Images successives d'une même caméra (confirmation sur 3 images, déduplication)
python -m pole_ia.pipeline dossier_frames --sequence --interval 0.5

# Tests unitaires et d'intégration
python -m unittest discover -s pole_ia/tests -t .
```

Chaque image produit `<nom>_pipeline.json` contenant :
* `detection` : JSON Détection du contrat (section 4), avec `helmet` / `safety_vest` = `present` / `missing` / `unknown` sur chaque personne ;
* `incidents_created` / `incidents_updated` : JSON Incident (section 5) ;
* `alerts` : demandes d'alerte (section 8.3) ;
* `candidates` : toutes les règles évaluées, avec le détail du score (pour le débogage).

Dans du code (serveur Flask du Raspberry Pi) :

```python
from pole_ia.pipeline import SafeSitePipeline
pipe = SafeSitePipeline(device_id="safesite-device-001", outbox_dir="outbox")
res = pipe.process(image_bytes, image_id=image_id, storage_uri=uri, captured_at=captured_at)
```

---

## 7. Phases 2 à 5 : service, outils et déploiement

| Besoin | Commande |
|---|---|
| Lancer le service IA (port 5001) | `python -m pole_ia.service.server` |
| Backend de test du contrat (port 5000) | `python -m pole_ia.tools.mock_backend --port 5000` |
| Simuler le dispositif IoT | `python -m pole_ia.tools.iot_simulator pole_ia/test --backend http://127.0.0.1:5000` |
| Préparer un dataset | `python pole_ia/training/scripts/prepare_dataset.py --source <dataset> --out pole_ia/training/data` |
| Augmentations terrain | `python pole_ia/training/scripts/augment_africa.py --data pole_ia/training/data` |
| Entraîner (GPU) | `python pole_ia/training/scripts/train.py --data pole_ia/training/data/safesite_data.yaml` |
| Export ONNX + INT8 | `python pole_ia/training/scripts/export_onnx.py --onnx pole_ia/models/safesite_yolov8n.onnx --int8 --calib <images>` |
| Évaluer par classe | `python -m pole_ia.tools.evaluate --model <onnx> --data pole_ia/training/data` |
| Benchmark / endurance | `python -m pole_ia.tools.benchmark --models <onnx> --duration 600` |
| Installer sur Raspberry Pi | `bash pole_ia/deploy/raspberry_pi/install.sh` |

Documentation : `docs/RAPPORT_PHASES_2_A_5.md` (état), `docs/INTERFACES_IA.md` (pour IoT et Fullstack),
`docs/INTEGRATION_PHASE5.md` (procédure Pi), `docs/LIMITES_ET_HYPOTHESES.md`.

## 8. Flux caméra (activable / désactivable)

```bash
python -m pole_ia.service.server --model models/safesite_yolov8n_int8.onnx
# puis ouvrir http://<IP_PI>:5001/api/v1/ia/camera/viewer  → bouton Activer / Désactiver
curl -X POST http://localhost:5001/api/v1/ia/camera/start -H "Content-Type: application/json" -d "{\"source\": 0}"
curl -X POST http://localhost:5001/api/v1/ia/camera/stop
```

Détails des endpoints `/camera/*` : `docs/INTERFACES_IA.md`.

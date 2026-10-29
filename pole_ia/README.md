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


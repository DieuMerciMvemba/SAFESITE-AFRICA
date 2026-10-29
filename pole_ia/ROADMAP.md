# ROADMAP OPÉRATIONNELLE DU PÔLE IA — SAFESITE AFRICA 🦺

* **Projet** : SafeSite Africa (Système intelligent de prévention des risques HSE sur chantiers)
* **Pôle** : Intelligence Artificielle (IA)
* **Partenaires** : Pôle IoT & Systèmes Embarqués, Pôle Fullstack
* **Référence Contrat** : `SAFESITE-INT-001`
* **Durée prévisionnelle** : 12 semaines (6 phases de 2 semaines)
* **Priorité de démarrage** : **Constitution du Dataset & Entraînement du Modèle YOLO sous Jupyter Notebook**

---

## 1. Vue d'Ensemble des 6 Phases

```mermaid
flowchart LR
    P1["Phase 1 (S1-S2)\nDatasets & Entraînement\nJupyter / YOLOv8"] --> P2["Phase 2 (S3-S4)\nÉvaluation, Fine-Tuning\n& Export ONNX"]
    P2 --> P3["Phase 3 (S5-S6)\nLogique Spatiale, Moteur\nHSE & Risk Engine"]
    P3 --> P4["Phase 4 (S7-S8)\nPipeline & Contrats API\n(SAFESITE-INT-001)"]
    P4 --> P5["Phase 5 (S9-S10)\nIntégration Matériel\n(Raspberry Pi & IoT)"]
    P5 --> P6["Phase 6 (S11-S12)\nValidation Terrain\n& Démonstrateur Final"]
```

---

## 2. Détail Opérationnel par Phase

### 🎯 PHASE 1 : Constitution du Dataset & Premier Entraînement (Semaines 1 & 2)
> **Objectif** : Rassembler les données, harmoniser les labels vers les classes officielles du MVP, configurer l'environnement Jupyter Notebook et entraîner une première version de référence (baseline) de notre modèle YOLO.

* **Semaine 1 — Acquisition et Préparation des Données** :
  * Téléchargement des jeux de données ouverts (Roboflow Construction Safety, Kaggle PPE, SHWD).
  * Harmonisation des classes selon notre taxonomie officielle :
    * `0: person`
    * `1: helmet` (ou `hard_hat`)
    * `2: safety_vest`
    * `3: fire`
    * `4: smoke`
    * `5: vehicle` / engins
  * Audit qualité et séparation stricte en répertoires `train` (70%), `val` (15%), `test` (15%).
  * Rédaction du fichier de configuration `safesite_data.yaml`.
* **Semaine 2 — Premier Entraînement sous Jupyter Notebook** :
  * Mise en place du Notebook d'expérimentation (`train_safesite_yolo.ipynb`).
  * Entraînement baseline sur architecture compacte : **YOLOv8n** (Nano, 3.2M params) et **YOLOv8s** (Small, 11.2M params).
  * Évaluation des premières métriques de convergence : pertes (*box_loss*, *cls_loss*, *dfl_loss*), Précision, Rappel et $mAP@50$.
* **Livrables Phase 1** :
  * Dataset local structuré et audité (`pole_ia/training/data/`).
  * Jupyter Notebook d'entraînement fonctionnel et reproductible.
  * Poids du premier modèle entraîné (`best_baseline.pt`).

---

### ⚙️ PHASE 2 : Optimisation, Augmentation & Export ONNX Edge (Semaines 3 & 4)
> **Objectif** : Rendre le modèle robuste aux conditions africaines (ensoleillement, poussière) et l'exporter au format ONNX pour exécution Edge ultra-rapide.

* **Semaine 3 — Robustesse et Fine-Tuning Spécifique** :
  * Application des augmentations ciblées (Document 04) : variations de contraste, simulation de forte lumière solaire, poussière, contre-jour et ombres portées dures.
  * Réentraînement ciblé sur les cas difficiles (*hard negatives*, personnes éloignées, détection de casque sous angle rasant).
* **Semaine 4 — Conversion & Quantification ONNX** :
  * Exportation PyTorch $\rightarrow$ ONNX (`opset=12`, simplification du graphe).
  * Optimisation et quantification numérique (FP16 / INT8) pour exécution sur CPU / Raspberry Pi.
  * Benchmark de latence locale avec `onnxruntime` (Cible : $< 150\text{ ms}$ par inférence).
* **Livrables Phase 2** :
  * Modèle final de détection `safesite_yolov8n.onnx` stocké dans `pole_ia/models/`.
  * Rapport de benchmark comparatif (latence CPU, mAP@50-95, empreinte mémoire).

---

### 🧠 PHASE 3 : Cœur Métier — Spatial, Moteur HSE & Risk Engine (Semaines 5 & 6)
> **Objectif** : Transformer les boîtes englobantes brutes en compréhension de sécurité et en score de risque (0 à 100).

* **Semaine 5 — Analyseur Spatial Anatomique (`spatial.py`)** :
  * Algorithme d'association géométrique Personne $\leftrightarrow$ Équipement EPI (intersection tête/casque, torse/gilet).
  * Algorithme de franchissement de périmètre / intrusion en zone interdite (Point-in-Polygon).
* **Semaine 6 — Moteurs HSE & Risque (`rule_engine.py` & `risk_engine.py`)** :
  * Implémentation du moteur de règles évaluant `HSE-PPE-001`, `HSE-PPE-002`, `HSE-ENV-001`.
  * Implémentation de la formule mathématique de risque du Document 08 :
    $$\text{Score} = f(\text{Gravité}, \text{Confiance IA}, \text{Exposition}, \text{Facteurs Aggravants}) \in [0, 100]$$
  * Classification officielle : `INFO` (0-24), `MEDIUM` (25-49), `HIGH` (50-74), `CRITICAL` (75-100).
* **Livrables Phase 3** :
  * Modules `spatial.py`, `rule_engine.py` et `risk_engine.py` testés et validés par des tests unitaires (`pole_ia/tests/`).

---

### 🔌 PHASE 4 : Contrats d'Échange & API Locale (Semaines 7 & 8)
> **Objectif** : Formaliser la production des livrables JSON et packager le pipeline pour dialogue inter-pôles.

* **Semaine 7 — Contrats de Données Stricts (`contracts.py`)** :
  * Validation stricte des schémas JSON du contrat `SAFESITE-INT-001` (Détection, Incident, Alerte).
  * Module d'alerte locale et de file d'attente hors-ligne (`alert_engine.py`).
* **Semaine 8 — Pipeline Intégré & Serveur Local Flask** :
  * Orchestration de bout-en-bout dans `pipeline.py` (Image entrée $\rightarrow$ JSON Détection $\rightarrow$ Incident $\rightarrow$ Alerte).
  * Exposition des endpoints locaux :
    * `POST /api/v1/detections`
    * `POST /api/v1/incidents`
    * `POST /api/v1/alerts`
* **Livrables Phase 4** :
  * Pipeline IA opérationnel avec serveur local de test autonome.

---

### 📡 PHASE 5 : Intégration Matériel & Systèmes Embarqués (Semaines 9 & 10)
> **Objectif** : Déployer et valider la chaîne avec les livrables du Pôle IoT (Raspberry Pi & ESP32-CAM).

* **Semaine 9 — Déploiement Raspberry Pi** :
  * Installation de l'environnement ONNX Runtime sur Raspberry Pi 4/5.
  * Ingestion des flux images réels transmis par le dispositif IoT.
* **Semaine 10 — Boucle d'Alerte Fermée** :
  * Déclenchement physique des signaux d'alerte IoT (vibreur haptique, buzzer) sur détection d'un risque `CRITICAL` ou `HIGH`.
  * Tests de résilience en cas de déconnexion réseau complète.
* **Livrables Phase 5** :
  * Démonstration fonctionnelle sur matériel réel en mode 100% offline.

---

### 🏁 PHASE 6 : Validation Terrain & Démonstrateur Final (Semaines 11 & 12)
> **Objectif** : Éprouver le système en conditions réelles et livrer le MVP documenté.

* **Semaine 11 — Stress Tests & Campagne d'Essais** :
  * Campagne de tests selon le protocole du Document 10 (falsification, faux positifs, réactivité sous fort soleil).
  * Ajustement fin des seuils de confiance pour supprimer les alertes parasites.
* **Semaine 12 — Démonstrateur End-to-End & Clôture** :
  * Démonstration complète : Capture IoT $\rightarrow$ Inférence IA locale $\rightarrow$ Alerte haptique immédiate $\rightarrow$ Remontée Dashboard Fullstack.
  * Remise du code source final, modèles optimisés et guide de déploiement.


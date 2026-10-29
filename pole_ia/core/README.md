# Cœur Algorithmique du Pôle IA (`pole_ia/core`)

Le dossier `core/` regroupe l'ensemble des modules d'exécution offline. Chaque fichier a une responsabilité unique, découplée et hautement testable.

---

## 1. Description Détaillée des Modules

### 📄 `contracts.py` — Contrats de Données & Schémas JSON
* **Rôle** : Implémenter les structures de données strictes (Dataclasses ou Pydantic) conformes au contrat inter-pôles `SAFESITE-INT-001`.
* **Objets clés** :
  * `DetectionResult` : Format officiel de détection (bounding boxes, classes, confiance, métadonnées du modèle).
  * `IncidentReport` : Format officiel d'incident (type, titre, score de risque, preuves visuelles, niveau).
  * `AlertRequest` : Format de déclenchement d'alerte (priorité, canaux, message).
* **Règle d'or** : Tout échange avec l'extérieur (IoT et Fullstack) doit obligatoirement transiter par ces formats validés.

### 📄 `preprocessor.py` — Validation & Prétraitement d'Image
* **Rôle** : Préparer et valider chaque image avant l'inférence.
* **Fonctionnalités** :
  * Contrôle de conformité de l'image (dimensions minimales, intégrité du fichier, luminosité/contraste).
  * Redimensionnement (letterbox / padding adapté à YOLO, ex: 640x640) sans déformation d'aspect ratio.
  * Normalisation des canaux de couleur (BGR vers RGB, mise à l'échelle `[0, 1]`, transposition `CHW`).

### 📄 `detector.py` — Moteur de Détection (Inférence ONNX Runtime)
* **Rôle** : Charger le modèle compact optimisé et exécuter l'inférence en local.
* **Moteur** : `onnxruntime` sur CPU avec multithreading ou accélérateur Edge.
* **Fonctionnalités** :
  * Chargement du graphe ONNX depuis `../models/`.
  * Inférence par lot ou image unitaire.
  * Post-traitement standard de détection : Non-Maximum Suppression (NMS), filtrage par seuil de confiance, re-projection des coordonnées vers la résolution d'origine de l'image.

### 📄 `spatial.py` — Analyseur Spatial & Relations Anatomiques
* **Rôle** : Analyser les relations géométriques entre les objets détectés pour déduire les violations.
* **Exemples de cas traités** :
  * **Casque** : Est-ce qu'une boîte `helmet` est positionnée dans le tiers supérieur de la boîte `person` avec une intersection suffisante (IoU / zone crânienne) ?
  * **Gilet** : Est-ce qu'un `safety_vest` recouvre le torse de la `person` ?
  * **Périmètre d'exclusion** : Une `person` intersecte-t-elle la zone polygonale d'une excavation ou d'un engin lourd ?

### 📄 `rule_engine.py` — Moteur de Règles HSE (`Local Rule Engine`)
* **Rôle** : Évaluer l'ensemble des règles HSE configurées sur le site à partir des relations spatiales déduites.
* **Fonctionnalités** :
  * Chargement des définitions de règles (depuis `../config/rules_hse.json`).
  * Vérification logique : si condition satisfaite (ex: `personne_detectee AND NOT casque_present`), déclenchement d'un incident candidat (`HSE-PPE-001`).
  * Gestion de l'hystérésis et du filtrage temporel (éviter les fausses alertes sur une seule frame floue).

### 📄 `risk_engine.py` — Moteur d'Évaluation du Risque (`Risk Engine`)
* **Rôle** : Calculer le score de risque officiel (0 à 100) et déterminer le niveau de sévérité.
* **Algorithme de calcul** :
  * Score basé sur la gravité intrinsèque de l'infraction.
  * Facteur de certitude (confiance de la détection).
  * Facteurs aggravants (hauteur, proximité d'engins, récurrence).
* **Niveaux normalisés** :
  * `0 – 24` : `INFO`
  * `25 – 49` : `MEDIUM`
  * `50 – 74` : `HIGH`
  * `75 – 100` : `CRITICAL`

### 📄 `alert_engine.py` — Gestionnaire d'Alertes et d'Incidents
* **Rôle** : Transformer l'évaluation du Risk Engine en actions concrètes et préparer le livrable.
* **Fonctionnalités** :
  * Sélection des canaux d'alerte : vibration locale (`local_vibration`), alarme sonore (`local_sound`), notification superviseur (`supervisor_notification`).
  * Instanciation des objets JSON `IncidentReport` et `AlertRequest` conformes au contrat.
  * Gestion de la file d'attente locale pour la synchronisation ultérieure avec le pôle Fullstack.

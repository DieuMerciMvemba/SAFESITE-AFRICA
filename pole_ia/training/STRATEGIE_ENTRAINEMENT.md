# STRATÉGIE D'ENTRAÎNEMENT & FABRICATION DU MODÈLE IA 🦺
## SafeSite Africa — Pôle Intelligence Artificielle

Ce document constitue la référence méthodologique et technique pour l'entraînement, l'évaluation et l'optimisation des modèles de vision par ordinateur du projet SafeSite Africa.

---

## 1. Vision et Objectifs Techniques

Le modèle de vision constitue le premier capteur analytique de notre système embarqué. Ses contraintes sont strictes :
* **Fonctionnement 100% Hors-Ligne (Offline)** : Inférence locale sur processeur sans accès Internet.
* **Cible Matérielle** : CPU Edge (Raspberry Pi 4 / 5 ou mini-PC industriel).
* **Budget de Latence** : $\le 150\text{ ms}$ par image en résolution $640 \times 640$.
* **Précision Cible** : $mAP@50 \ge 85\%$ sur les classes critiques (Personne, Casque, Gilet).
* **Architecture Retenue** : **YOLOv8n** (Nano - 3.2M de paramètres), avec possibilité de comparaison avec YOLO11n.

---

## 2. Découplage Fondamental : IA Visuelle vs Logique Métier

Pour éviter toute complexité inutile et garantir la robustesse du système :

```
┌──────────────────────────────────────┐
│       1. MODÈLE YOLO (Vision)        │
│ Détecte les faits bruts visibles :   │
│ • "person"                           │
│ • "helmet" (casque)                  │
│ • "safety_vest" (gilet)              │
│ • "vehicle" / "machinery"            │
└──────────────────┬───────────────────┘
                   │ Bounding Boxes + Confiances
                   ▼
┌──────────────────────────────────────┐
│     2. CODE PYTHON (Logique HSE)     │
│ Déduit les infractions et le risque :│
│ • spatial.py (le casque est-il       │
│   sur la tête de la personne ?)      │
│ • rule_engine.py (violation HSE)     │
│ • risk_engine.py (score 0 à 100)     │
└──────────────────────────────────────┘
```

> [!IMPORTANT]
> YOLO n'a **pas besoin d'apprendre la notion d'infraction** (comme `no_helmet` ou `danger`). YOLO repère uniquement la présence physique des objets. C'est notre couche logique (`core/spatial.py` et `core/rule_engine.py`) qui qualifie l'absence d'équipement et calcule la criticité.

---

## 3. Stratégie en 2 Étapes (Progressive & Maîtrisée)

### 🔹 Étape 1 : Modèle Baseline MVP (Priorité Immédiate)
* **Dataset source** : **Construction Site Safety** (Roboflow Universe / Miroir Kaggle).
* **Classes cibles initiales** :
  1. `person` : ouvriers, techniciens, piétons.
  2. `helmet` : casques de chantier visibles.
  3. `safety_vest` : gilets de sécurité haute visibilité.
  4. `vehicle` : engins de chantier, pelleteuses, chariots.
* **Objectif** : Avoir un premier modèle entraîné sous Jupyter Notebook en moins de 48h pour alimenter immédiatement le reste de notre architecture (`core/`).

### 🔹 Étape 2 : Extension & Robustesse Terrain (Afrique)
Une fois la baseline stabilisée ($mAP \ge 80\%$) :
* **Ajout de la classe Feu / Fumée** : Intégration d'un sous-ensemble contrôlé (500 à 800 images) pour couvrir les alertes environnementales urgentes.
* **Hard Negatives** : Injection d'images de chantier sans personnes ni EPI pour supprimer les faux positifs.
* **Adaptation au contexte climatique africain** :
  * Fort ensoleillement direct et surexposition.
  * Ombres portées dures et contrastées.
  * Poussière de terre battue et ambiance latéritique.
  * Contre-jour sur profil d'ouvrier.

---

## 4. Organisation des Données (`training/data/`)

Le dossier `data/` est organisé selon le standard Ultralytics YOLO :

```
pole_ia/training/data/
├── images/
│   ├── train/          # 70% des images
│   ├── val/            # 15% des images
│   └── test/           # 15% des images
├── labels/
│   ├── train/          # Annotations .txt normalisées (class_id x_center y_center w h)
│   ├── val/
│   └── test/
└── safesite_data.yaml  # Fichier descripteur YOLO
```

### Exemple de `safesite_data.yaml` :
```yaml
path: ../data
train: images/train
val: images/val
test: images/test

names:
  0: person
  1: helmet
  2: safety_vest
  3: vehicle
```

---

## 5. Hyperparamètres Recommandés pour l'Entraînement

Pour notre modèle **YOLOv8n** avec l'environnement `learning` :

| Paramètre | Valeur Recommandée | Justification |
|---|---|---|
| **Architecture** | `yolov8n.pt` | Modèle pré-entraîné COCO, très rapide à converger par Transfer Learning. |
| **Image Size (`imgsz`)** | `640` | Standard YOLO, équilibre optimal entre détection de petits objets (casque) et vitesse. |
| **Époques (`epochs`)** | `50` à `100` | Suffisant avec le transfer learning ; early stopping avec patience de 10-15 époques. |
| **Batch Size (`batch`)** | `16` (ou `8` selon GPU/RAM) | Assure la stabilité du gradient. |
| **Optimiseur** | `AdamW` ou `SGD` | Taux d'apprentissage initial `lr0=0.01` avec décroissance cosinus. |
| **Augmentation** | Actives (`mosaic=1.0`, `fliplr=0.5`, `hsv_v=0.4`) | Robustesse face aux conditions lumineuses difficiles. |

---

## 6. Pipeline de Déploiement : De PyTorch à ONNX Edge

Dès la fin de l'entraînement sous Notebook :
1. **Sélection du meilleur checkpoint** : `pole_ia/training/weights/best.pt`.
2. **Export ONNX optimisé** :
   ```bash
   yolo export model=weights/best.pt format=onnx opset=12 simplify=True dynamic=False imgsz=640
   ```
3. **Quantification FP16 / INT8** pour diviser la taille mémoire par 2 ou 4 et doubler la vitesse sur Raspberry Pi.
4. **Validation dans `models/`** : Le fichier final `safesite_yolov8n.onnx` est déposé dans `pole_ia/models/` et testé avec notre script `core/detector.py` via `onnxruntime`.

---

## 7. Plan d'Action Immédiat (Démarrage)

1. **Création du Jupyter Notebook d'entraînement** : `pole_ia/training/train_safesite_yolo.ipynb`.
2. **Téléchargement du dataset Construction Site Safety** dans `pole_ia/training/data/`.
3. **Vérification & audit rapide des annotations**.
4. **Lancement du premier entraînement Baseline**.


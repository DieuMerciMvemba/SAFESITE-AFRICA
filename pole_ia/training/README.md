# Atelier d'Entraînement et d'Export (`pole_ia/training`)

Ce dossier constitue l'environnement complet de fabrication des modèles d'IA pour SafeSite Africa. Il permet d'entraîner, d'ajuster (fine-tuning) et d'exporter les modèles vers ONNX.

---

## 1. Organisation Interne

```
training/
├── data/               # Données brutes et annotées
│   ├── images/         # train / val / test
│   ├── labels/         # annotations YOLO (format .txt normalisé)
│   └── data.yaml       # Fichier de configuration Ultralytics YOLO
│
├── weights/            # Poids PyTorch (.pt)
│   ├── pretrained/     # Poids initiaux (ex: yolov8n.pt)
│   └── runs/           # Sauvegardes d'entraînement et meilleurs checkpoints
│
└── scripts/            # Scripts d'automatisation
    ├── prepare_dataset.py  # Téléchargement, fusion, nettoyage et partitionnement
    ├── train.py            # Entraînement et fine-tuning PyTorch
    └── export_onnx.py      # Conversion en ONNX, validation et quantification
```

---

## 2. Description des Scripts

### 📄 `scripts/prepare_dataset.py`
* Télécharge ou extrait les sources de données (SHWD, Pictor OHS, Roboflow PPE).
* Harmonise les labels pour n'avoir que les classes officielles du MVP :
  * `0: person`
  * `1: helmet`
  * `2: no_helmet`
  * `3: safety_vest`
  * `4: no_safety_vest`
  * `5: fire`
  * `6: smoke`
* Applique les stratégies d'augmentation de données adaptées au contexte africain (Document 04 : variations de forte luminosité, ombres dures, poussière).
* Sépare en `Train` (70%), `Val` (20%), `Test` (10%).

### 📄 `scripts/train.py`
* Lance le fine-tuning avec PyTorch et Ultralytics YOLOv8.
* Suit les métriques clés à chaque époque : `mAP@50`, `mAP@50-95`, `Precision`, `Recall`.

### 📄 `scripts/export_onnx.py`
* Exporte le checkpoint `best.pt` au format ONNX :
  ```bash
  yolo export model=best.pt format=onnx opset=12 simplify=True
  ```
* Vérifie le graphe avec `onnx.checker` et teste une inférence échantillon avec `onnxruntime`.
* Copie le modèle validé directement dans `pole_ia/models/`.


# Stockage des Modèles IA (`pole_ia/models`)

Ce dossier est destiné à stocker les artefacts de modèles compilés et optimisés pour le déploiement sur la cible Edge (Raspberry Pi / mini-PC local).

---

## 1. Format Exclusif : ONNX (`.onnx`)

Conformément à la spécification technique offline (Document 05) :
* Les modèles en production sont exclusivement au format **ONNX** (`Open Neural Network Exchange`).
* Exécutés via **`onnxruntime`** (déjà configuré dans notre environnement Conda).

### Avantages pour SafeSite Africa :
1. **Zéro dépendance lourde** : Inférence directe sans avoir besoin d'installer PyTorch ou CUDA sur le boîtier Edge.
2. **Latence optimisée** : Support des optimisations de graphe (fusion d'opérateurs) et de la quantification numérique (`FP16` ou `INT8`).
3. **Consommation énergétique réduite** : Indispensable pour préserver l'autonomie et limiter l'échauffement thermique en environnement africain chaud.

---

## 2. Modèles Attendus pour le MVP

* `safesite_yolov8n.onnx` : Modèle principal de détection multi-classes (personnes, casques, gilets, feu, fumée, engins).
  * Résolution d'entrée standard : `640x640x3` (normalisé RGB).
  * Cible de latence : `< 150 ms` par frame sur CPU.
* *(Optionnel / Phase ultérieure)* `safesite_classifier.onnx` : Modèle secondaire ultra-léger pour lever les doutes sur des cas complexes.

---

## 3. Modèles présents

| Fichier | Taille | Inférence (CPU x86, 4 cœurs) | Usage |
|---|---|---|---|
| `safesite_yolov8n.onnx` | 12,8 Mo | ~45 ms | référence FP32 |
| `safesite_yolov8n_int8.onnx` | 3,7 Mo | ~24 ms | candidat Raspberry Pi — recalibrer sur 100-300 vraies images avant le terrain |

Produit par : `python pole_ia/training/scripts/export_onnx.py --onnx pole_ia/models/safesite_yolov8n.onnx --int8 --calib <images>`


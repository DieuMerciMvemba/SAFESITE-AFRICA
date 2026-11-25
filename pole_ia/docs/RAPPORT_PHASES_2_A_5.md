# Rapport d'avancement — pôle IA, phases 2 à 5 (25/11/2026)

Légende : ✅ fait et testé ici — 🟡 prêt, à exécuter avec données / matériel — ⏳ dépend d'un autre pôle

## Phase 2 — Modèle de détection
* ✅ `training/scripts/prepare_dataset.py` : fusion de datasets YOLO, harmonisation des classes
  (`training/class_mapping.json`), dédoublonnage, split 70/15/15 sans fuite, audit.
* ✅ `training/scripts/augment_africa.py` : soleil fort, poussière latéritique, ombres dures, contre-jour.
* ✅ `training/scripts/export_onnx.py` : export ONNX, vérification, quantification INT8 (tête YOLO gardée en FP32).
  Résultat : 12,8 Mo → 3,7 Mo, inférence 45 → 24 ms (CPU x86), mêmes détections que le FP32 sur les images de test.
* ✅ `tools/evaluate.py` : précision, rappel, F1, AP@50 par classe et confusions.
* ✅ `tools/benchmark.py` : latence, mémoire, température, endurance.
* 🟡 `training/scripts/train.py` : entraînement v2 avec feu / fumée → à lancer sur GPU (Colab) avec le dataset feu/fumée.
* 🟡 Évaluation sur un **jeu de test indépendant** annoté (pas encore disponible).

## Phase 3 — Décision HSE
* ✅ Règles des 6 cas d'usage dans `config/local_rules.json` (v1.1), dont trou non balisé et travail en hauteur.
* ✅ Cas incertains : état `unknown`, statut `needs_verification`, règle « vérification humaine » sans alarme.
* ✅ Risk Engine : score expliqué (`breakdown`), proximité feu / trou / engin, multi-dangers, confiance de décision.
* ✅ Module CLIP optionnel, déclenché seulement sur les scènes ambiguës (testé avec un mini-modèle ONNX).
* ✅ 20 tests de cas d'usage (`tests/test_use_cases.py`).
* 🟡 Évaluation réelle de CLIP sur Pi (voir `LIMITES_ET_HYPOTHESES.md`).

## Phase 4 — Interfaces
* ✅ Service IA Flask (`service/server.py`) : `/analyze`, `/health`, `/sync`, `/outbox`, erreurs au format du contrat.
* ✅ Envoi au backend (`service/backend_client.py`, `service/delivery.py`), idempotent, ordonné.
* ✅ Backend de test conforme au contrat (`tools/mock_backend.py`) pour le Fullstack.
* ✅ Documentation pour les autres pôles : `docs/INTERFACES_IA.md`.
* ⏳ Tests d'intégration avec le vrai backend Fullstack.

## Phase 5 — Matériel et alertes
* ✅ Réception et contrôle des images IoT, décision d'alerte immédiate dans la réponse.
* ✅ Alerte directe vers l'IoT et buzzer GPIO si le backend est coupé.
* ✅ Hors ligne : conservation sur disque, resynchronisation sans doublon, reprise après redémarrage.
* ✅ Simulateur du dispositif (`tools/iot_simulator.py`).
* 🟡 Installation et benchmark sur Raspberry Pi 4 (`deploy/raspberry_pi/install.sh`).
* ⏳ Images réellement capturées par le dispositif, URL d'alerte du dispositif.

## Tests
`python -m unittest discover -s pole_ia/tests -t .` → **89 tests, tous OK** (25/11/2026), dont
14 critères d'acceptation du contrat couverts côté IA (INT-01, 03, 04, 05, 08, 10, 11, 12, 13, 14).

Détails : `INTERFACES_IA.md`, `INTEGRATION_PHASE5.md`, `LIMITES_ET_HYPOTHESES.md`, `benchmark/`.

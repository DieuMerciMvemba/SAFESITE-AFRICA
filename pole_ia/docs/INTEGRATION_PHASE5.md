# Phase 5 — Intégration avec le matériel et le système d'alerte

Objectif roadmap : *une image capturée par le dispositif doit pouvoir être analysée, produire une
décision, générer un incident si les conditions sont remplies et entraîner une demande d'alerte appropriée.*

## 1. Ce qui est prêt et testé (sans matériel)

| Activité roadmap | Réalisation | Test |
|---|---|---|
| 1. Réception des images IoT | `POST /api/v1/ia/analyze` (multipart ou JSON / `storage_uri`) | `test_service_integration` |
| 2. Identifiants, horodatages, formats | UUID, ISO 8601 UTC, dispositif déclaré, JPEG/PNG, taille, horloge, résolution, qualité | `TestInputValidation` (7 tests) |
| 3. Exécution sur Raspberry Pi | `deploy/raspberry_pi/install.sh` + service systemd | **à faire sur le Pi** |
| 4. Performances images réelles | `tools/benchmark.py`, `tools/iot_simulator.py` | PC : 36 ms/image (INT8) — **Pi à mesurer** |
| 5. Demandes d'alerte | `local_alert` dans la réponse + `POST /alerts` + envoi direct IoT si backend coupé + buzzer GPIO | INT-08, INT-12, fallback IoT |
| 6. Transmission au backend | détection → incident → alerte, idempotente | INT-03, INT-05, INT-14 |
| 7. Perte de connexion | file `outbox/pending`, renvoi auto, pas de doublon | INT-10, INT-11 |
| 8. Conservation locale | chaque objet écrit sur disque avant envoi, survit au redémarrage | `test_results_survive_restart` |
| 9. Mémoire et température | `/health` (`rss_mb`, `temperature_c`, `throttled`) + `benchmark --duration` | PC : mémoire stable 188 Mo sur 430 images |
| 10. Corrections inter-pôles | voir § 4 | — |

## 2. Procédure sur le Raspberry Pi 4

```bash
git clone <dépôt> && cd SAFESITE_AFRICA
bash pole_ia/deploy/raspberry_pi/install.sh      # dépendances, tests, benchmark, service systemd
curl http://127.0.0.1:5001/api/v1/ia/health
```

1. **Choisir le modèle** selon le benchmark Pi : si `safesite_yolov8n.onnx` dépasse 150 ms, passer
   `model_path` à `models/safesite_yolov8n_int8.onnx` dans `config/ia_service.json`
   (après recalibration INT8 sur de vraies images).
2. **Déclarer le dispositif** dans `known_devices` (`ia_service.json`) et sa zone dans `site_zones.json`.
3. **Brancher le backend** : `backend.base_url` = URL de l'API Fullstack.
4. **Endurance** (30 min, relevé mémoire + température toutes les 10 s) :
   `python -m pole_ia.tools.benchmark --duration 1800 --out pole_ia/docs/benchmark`
   Critères : 0 erreur, mémoire stable, température < 80 °C, `throttled = 0x0`.
5. **Images réelles** : récupérer 20-50 images du dispositif, les rejouer :
   `python -m pole_ia.tools.iot_simulator dossier_images --backend http://<pi>:5000`
6. **Test de coupure** : arrêter le backend, envoyer un cas critique → `local_alert.required = true`,
   `/outbox` montre des objets `pending` ; relancer le backend → `POST /sync` → tout passe en `synced`,
   aucun doublon côté backend.

## 3. Rapport de fonctionnement hors ligne (machine de développement, 25/11/2026)

Scénario exécuté avec le vrai modèle INT8, le service IA et le backend de test :

| Étape | Résultat |
|---|---|
| 5 images « sans casque » successives | 3e image : incident `missing_helmet` 75 CRITICAL, alerte son + vibration ; images 4-5 : incident mis à jour, pas de nouvelle alerte |
| Backend arrêté, 3 nouvelles images | réponses HTTP 200 en 37-55 ms, décision rendue ; 3 détections + 1 incident en attente sur disque |
| Backend relancé, `POST /sync` | 4 objets envoyés, 0 en attente, 0 doublon |
| Santé du service | modèle `safesite_yolov8n_int8`, RAM 155 Mo, backend `online` |

## 4. Points à valider avec les autres pôles

**Pôle IoT**
* Nombre d'images envoyées par réveil PIR (la confirmation EPI demande 3 images en 5 s).
* URL locale du dispositif pour l'alerte directe (`iot_fallback.alert_url`) et format attendu.
* Résolution et compression des images (au moins 640 px sur le petit côté recommandé).
* Synchronisation de l'horloge (NTP ou RTC) : sinon avertissements `captured_at_dans_le_futur`.

**Pôle Fullstack**
* Idempotence de `POST /incidents` (mise à jour d'un incident ouvert avec le même `incident_id`).
* Dossier partagé des images (`storage_root`) si l'IA lit les images déposées par le backend.
* Port : API commune sur 5000, service IA sur 5001 (ou blueprint monté dans l'app Fullstack).
* Corrections du contrat : `model.name` (ONNX et non `yolov8n_tflite`) ; noms d'incidents à
  harmoniser dans les README (on suit le contrat).

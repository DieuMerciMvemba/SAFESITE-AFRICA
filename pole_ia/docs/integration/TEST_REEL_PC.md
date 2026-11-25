# Test réel du pôle IA sur le PC de développement

Date : 25/11/2026. Tout a tourné en réel : vraie webcam, vrai modèle ONNX, sans `mock_backend` ni `iot_simulator`.

## Machine et environnement

| Élément | Valeur |
|---|---|
| CPU | Intel Core i5-6200U @ 2.30 GHz (2 cœurs / 4 threads) |
| RAM | 7,9 Go |
| OS | Windows 11 Pro 10.0.26100 |
| Env Conda | `learning` — Python 3.11.15 |
| OpenCV | 4.13.0 (≥ 4.7, `NMSBoxesBatched` OK) |
| onnxruntime | 1.26.0 (CPUExecutionProvider) |
| Flask | 3.1.3 |
| numpy | 2.4.4 |
| onnx | 1.21.0 |
| psutil / pyyaml | absents au départ, installés via `pip install -r pole_ia/requirements.txt` → psutil 7.2.2, pyyaml 6.0.4 |

## Tests unitaires

`python -m unittest discover -s pole_ia/tests -t .` → **100 tests, OK** (≈ 34 s). Les 100 tests passent aussi après le correctif décrit plus bas.

## Webcam

* Index **0** : s'ouvre avec `CAP_DSHOW`, résolution **640 × 480**. Selon les essais, l'ouverture prend de 1 à 17 s.
* Index 1 : absent (« can't be used to capture by index »).
* Les premières images après ouverture peuvent être noires (auto-exposition). Le service n'est pas concerné, car il lit en continu.

## Service IA réel (`python -m pole_ia.service.server --model models/safesite_yolov8n_int8.onnx`, port 5001)

| Test | Résultat |
|---|---|
| `GET /health` | `status: ok`, `ai_engine: ok`, modèle `safesite_yolov8n_int8`, RSS ≈ 111 Mo au démarrage, 130 Mo après le test |
| `POST /camera/start {"source":0,"interval_seconds":1.0}` | 1ʳᵉ image traitée en 3 s ; 23 images en 22 s (≈ 1 img/s, conforme à l'intervalle) |
| Temps par image (caméra) | inférence 190–340 ms ; traitement 230–365 ms ; moyenne `processing_ms_avg` = 275–307 ms (run 2), 250 ms (run 1, 147 images) |
| Objets détectés | `person` 1, `no_helmet` 1–2, `no_mask` 1, parfois `no_safety_vest`, `safety_cone` |
| Incidents | **`missing_helmet` CRITICAL**, score 80–90 : 1 incident créé (confirmé puis mis à jour), 1 alerte |
| `GET /camera/latest.jpg` | 200 `image/jpeg`, 34 Ko → `capture_reelle.jpg` (boîtes et bandeau « missing_helmet 80 CRITICAL ») |
| `GET /camera/stream` | 200 `multipart/x-mixed-replace; boundary=frame` ; 130 Ko en 4 s = 5 JPEG |
| `POST /analyze` (image webcam réelle) | 200 en 204 ms aller-retour ; inférence 119 ms, traitement 150 ms ; `person` 0.74, `no_safety_vest` ×2, `no_mask` 0.34 ; `incidents: []`, `local_alert.required: false`, `delivery: "queued"` ; image : `analyze_input.jpg` |
| `GET /outbox` | **pending : 88 détections, 1 incident, 1 alerte** ; synced 0 ; rejected 0 |
| `POST /camera/stop` | `running: false`, `state: stopped` (86 images au run 2) |
| `/health` final | `backend.online: false`, `last_error: "HTTP 404"`, `outbox_pending` 88/1/1 |

## Benchmark (`python -m pole_ia.tools.benchmark`, 4 images, 30 exécutions, 4 threads, serveur arrêté)

| Modèle | Taille | Inférence p50 / p95 | Pipeline p50 / p95 | Img/s | RAM |
|---|---|---|---|---|---|
| FP32 `safesite_yolov8n.onnx` | 12,8 Mo | 102,0 / 113,6 ms | 139,9 / 151,9 ms | 7,1 | 164 Mo |
| INT8 `safesite_yolov8n_int8.onnx` | 3,7 Mo | 77,5 / 94,8 ms | 113,0 / 131,3 ms | 8,8 | 127 Mo |

Sur ce PC, l'INT8 est 24 % plus rapide et occupe 23 % de RAM en moins. Le détail est dans `benchmark_pc/`. Remarque : l'outil affiche « Windows 10 », car `platform.release()` renvoie 10 sous Windows 11.

En service, les temps sont plus élevés (≈ 120–340 ms) qu'au benchmark (≈ 113 ms). C'est attendu : l'annotation, l'encodage JPEG et l'écriture disque s'y ajoutent, et la machine fait tourner d'autres programmes en même temps.

## Problèmes rencontrés et corrections

1. **Le port 5000 est déjà occupé par un autre serveur** : un Node/Express sur ce PC (`node --env-file=.env server.js`), qui n'est pas le backend SafeSite. Il répond **404** aux routes `/api/v1/detections`, etc. Le service classait ce 404 comme « refus définitif ». Au run 1, les objets (129 détections, 1 incident, 1 alerte) sont donc partis dans `outbox/rejected/` au lieu de rester en file.
   **Correctif (minimal)** dans `pole_ia/service/backend_client.py` : un 404 ou un 405 est maintenant traité comme `OFFLINE`, car la route est absente (API commune pas déployée ou autre service sur le port). L'objet reste donc en attente et est renvoyé plus tard. Les 400 et 422 restent des refus définitifs. Après le correctif : 0 rejeté et 90 objets en attente.
   La sortie du run 1 a été déplacée hors du projet, dans le scratchpad de la session, et n'a pas été supprimée.
2. **`/analyze` avec une capture faite pendant que la caméra du service tourne** : la deuxième ouverture de la webcam renvoie une image noire (avertissements `too_dark` et `blurry`, aucune détection). La webcam s'utilise en exclusivité. Le test a été refait après `camera/stop`, avec un temps de chauffe de l'exposition, et le résultat est bon.
3. `conda run` garde la sortie en mémoire tampon et bloque avec la webcam. Les commandes ont donc été lancées avec `C:\Users\dM\anaconda3\envs\learning\python.exe` directement.

## Fichiers produits

* `pole_ia/docs/integration/TEST_REEL_PC.md` (ce rapport)
* `pole_ia/docs/integration/capture_reelle.jpg` : image annotée réelle
* `pole_ia/docs/integration/analyze_input.jpg` : image envoyée à `/analyze`
* `pole_ia/docs/integration/benchmark_pc/benchmark_AMD64.{json,md}`
* `pole_ia/outbox/pending/...` : file hors ligne réelle (88/1/1)
* `pole_ia/storage/images/...` : images de preuve enregistrées par le service (≈ 2,3 Mo)

# Benchmark du pipeline IA SafeSite

* Machine : AMD64 — Windows 10 — 4 cœurs — Python 3.11.15
* Date : 2026-11-25 18:46
* Images : 4 — exécutions : 30

| Modèle | Taille | Inférence p50 / p95 | Pipeline p50 / p95 | Img/s | RAM | Temp. |
|---|---|---|---|---|---|---|
| safesite_yolov8n.onnx | 12.8 Mo | 102.0 / 113.6 ms | 139.9 / 151.9 ms | 7.1 | 164.2 Mo | — |
| safesite_yolov8n_int8.onnx | 3.7 Mo | 77.5 / 94.8 ms | 113.0 / 131.3 ms | 8.8 | 127.2 Mo | — |

Cible du contrat : ≤ 150-200 ms par image sur Raspberry Pi 4.

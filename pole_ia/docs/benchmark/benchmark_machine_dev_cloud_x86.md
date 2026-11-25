# Benchmark du pipeline IA SafeSite

* Machine : x86_64 — Linux 6.18.44-fc-v880 — 4 cœurs — Python 3.13.18
* Date : 2026-11-25 16:25
* Images : 4 — exécutions : 20

| Modèle | Taille | Inférence p50 / p95 | Pipeline p50 / p95 | Img/s | RAM | Temp. |
|---|---|---|---|---|---|---|
| safesite_yolov8n.onnx | 12.8 Mo | 45.0 / 53.2 ms | 57.7 / 63.8 ms | 17.3 | 192.1 Mo | — |
| safesite_yolov8n_int8.onnx | 3.7 Mo | 24.0 / 27.3 ms | 35.8 / 40.0 ms | 27.9 | 166.2 Mo | — |

## Endurance

* Durée : 25 s — images : 430 — erreurs : 0
* Mémoire début → fin : [187.7, 187.7] Mo
* Température max : None °C

Cible du contrat : ≤ 150-200 ms par image sur Raspberry Pi 4.

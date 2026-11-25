# Test du service IA avec backend de test et flux caméra — 2026-11-25

Machine : poste de développement cloud x86 (pas encore le Raspberry Pi). Modèle : `safesite_yolov8n_int8.onnx`.

## Tests automatiques
`python -m unittest discover -s pole_ia/tests -t .` → **100 tests OK** (dont 11 nouveaux dans `tests/test_camera.py`).

## Test réel en HTTP (backend de test :5000 + service IA :5001)

| Étape | Résultat |
|---|---|
| `/health` | modèle chargé, backend configuré, caméra arrêtée |
| Simulateur IoT, 4 envois de « sans casque.png » | incident `missing_helmet` confirmé à la 3e image, alerte CRITICAL (son + vibration) une seule fois, puis mise à jour sans nouvelle alerte |
| `POST /camera/start` sur le dossier `test/` (0,3 s) | 20 images en 6 s, 34,5 ms par image en moyenne, 2 incidents créés (casque, gilet), pas de doublon |
| `/camera/frames`, `/camera/latest.jpg`, `/camera/stream` | historique correct, JPEG annoté, 11 images MJPEG reçues en 3 s |
| `/camera/viewer` (navigateur sans écran) | bouton Activer → « en marche », liste d'images, Désactiver → « arrêté », aucune erreur JavaScript |
| `POST /camera/stop` | flux arrêté, plus aucune image analysée |
| Backend coupé, caméra active | analyse continue : 1 incident + 1 alerte décidés, 11 détections + 1 incident + 1 alerte en attente |
| Backend relancé | renvoi automatique : 11 détections, 1 incident, 1 alerte reçus, rien en double, file vide |

## Reste à tester sur le matériel
Webcam réelle / caméra du Pi / ESP32-CAM (`source` = 0 ou URL), vitesse sur Raspberry Pi 4, vrai backend Fullstack.

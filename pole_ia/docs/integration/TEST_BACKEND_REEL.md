# Test réel pôle IA ↔ backend Fullstack — 25/11/2026 (≈20:05 heure locale)

Backend testé : `http://10.100.138.152:3001/api/v1` (adresse confirmée par dM).
Statut : **BLOQUÉ — authentification**. Le backend exige une authentification sur toutes
les routes sauf `/health`, et le pôle IA n'a aucun jeton (`SAFESITE_API_TOKEN` vide dans `.env`).

## 1. Tests unitaires

`python -m unittest discover -s pole_ia/tests -t .` → **107 tests, OK** (82 s).

## 2. Configuration effective

- `.env` à la racine : `SAFESITE_BACKEND_URL=http://10.100.138.152:3001/api/v1` → URL effective correcte.
- `SAFESITE_BACKEND_ENABLED=true`, `SAFESITE_DEVICE_ID=safesite-device-001`, port IA 5001.
- `SAFESITE_API_TOKEN` : **non renseigné** → aucun en-tête `Authorization` n'est envoyé
  (`backend_client.py` n'ajoute `Bearer <token>` que si le jeton existe).

## 3. Sonde du backend réel (lecture seule, sans jeton)

| Requête | Code | Corps (abrégé) |
|---|---|---|
| GET `/health` | 200 | `{"status":"ok","service":"safesite-api","database":"ok","ai_engine":"standby","storage":"ok"}` |
| GET `/images/00000000-…` | 401 | `{"success":false,"error":{"code":"UNAUTHORIZED","message":"Authentification requise ou invalide."}}` |
| GET `/detections/00000000-…` | 401 | idem |
| GET `/incidents` | 401 | idem |
| GET `/alerts` | 401 | idem |
| POST `/images` (vide) | 401 | idem — le contrôle d'auth passe avant la validation |
| GET `/zzz-inexistant` | 404 | `{"code":"NOT_FOUND","message":"Ressource introuvable."}` |

Réseau : backend joignable, réponses en < 1 s. Le format d'erreur suit l'enveloppe du contrat
(`success`, `error.code`, `error.message`, `error.details`, `timestamp`).
L'existence réelle de `POST /images` ne peut pas être confirmée tant que l'auth bloque en amont.

## 4. Situation trouvée sur le PC

- Un ancien service IA tournait déjà sur le port 5001 (PID 15476, lancé à 19:24 avec
  `python -m pole_ia.service.server`, donc **avant** les changements d'envoi d'images de 19:57) :
  webcam active depuis ≈43 min, 1 182 images traitées, 8 incidents créés.
- Tous ses envois au vrai backend ont été refusés : `outbox/rejected` = **2 210 détections,
  11 incidents, 11 alertes**, tous en **HTTP 401 UNAUTHORIZED**
  (premier refus 18:27 UTC, dernier 19:09 UTC). Rien n'a été écrit dans la base du dev Fullstack.
- J'ai arrêté uniquement sa boucle caméra (`POST /api/v1/ia/camera/stop`) pour stopper
  ≈1 requête 401/s vers le backend. Le processus lui-même tourne encore.

## 5. Étapes non réalisées

L'archivage de `pole_ia/outbox`, le lancement du nouveau service, le test caméra avec envoi
d'images et la vérification côté backend n'ont pas été faits : sans jeton, chaque POST
(`/images`, `/detections`, `/incidents`, `/alerts`) se termine par 401, le résultat est déjà connu.

## 6. Pour débloquer

1. Le dev Fullstack fournit le mode d'authentification attendu pour un équipement IA
   (jeton Bearer de service ? clé d'API ? route de login device ?) et un jeton de test.
2. dM le met dans `.env` : `SAFESITE_API_TOKEN=<jeton>` (jamais dans git ni dans les logs).
3. Arrêter l'ancien service (PID 15476), archiver `pole_ia/outbox`, relancer le test complet.

## 7. Lecture du contrat SAFESITE-INT-001 (v1.0) sur l'authentification

- §10 : le 401 signifie « Authentification requise ou invalide ». Le backend renvoie exactement
  ce message dans l'enveloppe d'erreur standard (`success`, `error.code/message/details`, `timestamp`).
- §11 : « Les API doivent être accessibles uniquement aux composants autorisés », et les données
  d'authentification ne doivent pas apparaître en clair dans les logs. **Aucun mécanisme n'est fixé**
  (ni en-tête, ni format de jeton, ni route de login pour un équipement).
- §16 : « Politique d'authentification et de contrôle d'accès » fait partie des décisions
  **encore à valider**. Ces décisions ne doivent pas bloquer les premières interfaces de test.
- Conclusion : le backend a choisi d'exiger l'authentification, ce que le contrat permet. Le pôle IA
  envoie `Authorization: Bearer <SAFESITE_API_TOKEN>`, mais ce n'est qu'une hypothèse de notre côté.
  Le mécanisme doit être confirmé par le dev Fullstack, puis ajouté au contrat (§15 : proposé,
  discuté, validé, nouvelle version).

Autres points du contrat à noter pour ce test :
- §6.2 / §12 : `POST /images` est attribué à « IoT / Backend ». L'envoi des images par l'IA quand
  elle capture elle-même (webcam branchée sur le service) suit le format §6.3, mais il faut
  confirmer que le backend accepte ce cas.
- §6.1 : le port recommandé est 5000, mais il est configurable. Le backend réel est sur 3001.
- §16 : la taille maximale et les formats d'image acceptés ne sont pas encore fixés
  (le backend pourrait répondre 413 ou 415).

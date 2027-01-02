# SafeSite Africa : proposition de zonage HSE et règles par zone

Version 0.1, 09/12/2026. Proposition du pôle IA pour les pôles Fullstack et IoT. À valider avec un responsable HSE avant d'être reportée dans le contrat SAFESITE-INT-001.

---

## 1. En résumé

1. **Le modèle ne connaît pas les zones et ne doit pas les connaître.** Il détecte des objets : personne, casque, gilet, engin, trou, etc. C'est la couche « spatial + règles » qui décide, pour chaque personne, **dans quelle zone se trouvent ses pieds** et donc **quelles règles s'appliquent à elle**. Une même image peut contenir une zone verte et une zone rouge.
2. On adopte **5 niveaux de zones** inspirés des pratiques des majors du BTP et des solutions du marché : Verte (libre), Jaune (chantier général), Orange (engins et circulation), Rouge (travaux critiques) et Noire (exclusion). On y ajoute des **zones dynamiques** autour des engins et sous les charges levées.
3. Chaque niveau a une **matrice EPI** (casque, gilet, harnais, etc.) et une **liste de règles actives**. Tout est dans la configuration, sans réentraîner le modèle.
4. **Le Fullstack devient la source de vérité des zones.** Le responsable HSE y dessine les polygones sur une capture de chaque caméra, fixe la matrice EPI, les horaires et les permis de travail. L'IA récupère cette configuration (versionnée) et continue de fonctionner hors ligne avec la dernière version reçue.
5. **L'IoT apporte ce que la caméra ne sait pas faire** : alerte locale par zone (gyrophare ou sirène), contrôle EPI au portique d'entrée, badge pour les autorisations (sans reconnaissance faciale) et heartbeat des équipements.

---

## 2. Où en est SafeSite aujourd'hui

Ce qui existe déjà dans `pole_ia` (commit b148750 du 09/12/2026) :

| Élément | État |
|---|---|
| `config/site_zones.json` | 3 zones (`OFFICE`, `CONSTRUCTION`, `MACHINE_AREA`), `required_ppe` par zone, polygones `restricted_areas` |
| `core/spatial.py` | EPI associé à chaque personne, point au sol (`foot_point`) dans un polygone interdit, proximité engin, feu et trou **en pixels** |
| `core/rule_engine.py` | Règles filtrées par `zone_type` (`applies_to.zones`), drapeaux `HELMET_REQUIRED` / `SAFETY_VEST_REQUIRED` tirés de `required_ppe` |
| `config/risk_config.json` | Bonus de risque par type de zone (OFFICE 0 … CRITICAL_AREA 30) |

**Limite principale :** la zone est choisie **par caméra** (`devices → zone_id`). Toute l'image hérite d'un seul type de zone. Sur un vrai chantier, une caméra voit souvent un passage piéton (vert), une aire de travail (jaune) et le rayon d'action d'une pelle (orange ou rouge). Avec le modèle actuel, on doit choisir entre deux mauvaises options : trop d'alertes sur le passage piéton, ou aucune alerte dans la zone dangereuse.

Autres limites :
- Distances en **pixels relatifs à la taille de la personne**, et non en mètres. Or les règles HSE parlent en mètres (par exemple 5 m autour d'un engin).
- Pas d'**horaires** : une zone de levage n'est dangereuse que pendant le levage.
- Pas d'**autorisations** : un conducteur ou un chef d'équipe habilité déclenche une intrusion en zone interdite.
- Les zones sont **éditées à la main dans un JSON** sur le Raspberry Pi, alors que le Fullstack a déjà un système complet.

---

## 3. Ce que font les autres

### 3.1 Solutions du marché (vision par ordinateur HSE)

| Solution | Ce qu'on en retient |
|---|---|
| **Intenseye** (Area Controls) | Chaque zone est **dessinée sur la vue caméra** et reçoit sa propre règle : zone machine restreinte, accès réservé aux personnes autorisées, risque de collision piéton/véhicule, nombre max/min de personnes, objet interdit, **zone à horaires**, zone qui doit rester occupée. Trois ou quatre paramètres par règle, à refaire seulement si la caméra bouge. Chaque alerte part avec une image et une vidéo de 12 s vers les responsables HSE. |
| **viAct, Protex AI, Voxel, Everguard** | Mêmes briques : EPI par zone, zones de danger autour des engins, travail en hauteur, tableaux de bord par zone et par équipe, tendances plutôt qu'alertes isolées. Le marché se positionne comme **outil d'amélioration continue** pour le responsable HSE, pas comme outil de sanction. |
| **Roboflow / Ultralytics** (briques ouvertes) | Le schéma standard est : détection (YOLO), puis polygones de zones, puis test du point au sol, puis règles métier. C'est exactement l'architecture de SafeSite, il faut juste la généraliser. |

### 3.2 Pratiques HSE de référence

- **Séparation piétons / engins** (HSE UK, guide « Separating pedestrians and vehicles ») : zones d'exclusion où les piétons n'entrent pas pendant le travail des engins, cheminements piétons séparés, barrières, marquage, passages piétons balisés, restrictions de circulation aux heures de pointe (relève d'équipe).
- **Zones d'interface personnes / engins** (Balfour Beatty, HSF-RM-0047A) : angles morts du conducteur, rayon extérieur de détection autour des engins (typiquement **5 m**), **zone d'exclusion de levage** fixée par l'analyse de risque avec un surveillant désigné, **zone de chute d'objets** sous les nacelles, angle mort de recul des véhicules.
- **Hiérarchie des mesures de prévention (ISO 45001)** : supprimer, puis substituer, puis protéger collectivement (barrières, balisage), puis agir sur l'organisation (permis, horaires), et seulement ensuite les EPI. Conséquence pour nous : l'IA doit aussi signaler les **protections collectives manquantes** (trou non balisé, barrière absente), pas seulement le casque.
- **Cadre RDC** : l'employeur est responsable des mesures de prévention (Code du travail 2002, art. 160 à 167). Il doit former les travailleurs (art. 164) et fournir des EPI adaptés au travail (Convention collective interprofessionnelle 1995, art. 34). Un comité de sécurité et d'hygiène peut être imposé (arrêté de 2018). SafeSite peut fournir à ce comité et à l'inspection du travail des **preuves datées** et des statistiques par zone. *À faire confirmer par un juriste HSE local.*

### 3.3 Leçons pour SafeSite

1. Les zones se dessinent **sur l'image de chaque caméra**, et plusieurs zones par caméra est la norme.
2. La règle dépend de **la zone, de l'heure et de l'autorisation de la personne**, pas seulement de ce que voit le modèle.
3. Les alertes utiles sont **peu nombreuses, confirmées et accompagnées d'une preuve** (image ou clip). Un système qui crie toutes les secondes est coupé au bout d'une semaine.
4. La valeur pour le responsable HSE est dans **les tendances par zone** : quelle zone, quelle heure, quel type d'écart, et si l'écart baisse après l'action corrective.

---

## 4. Le modèle de zonage proposé

### 4.1 Cinq niveaux

| Niveau | Code `zone_type` | Exemples | Accès | EPI obligatoires (vérifiables par caméra) |
|---|---|---|---|---|
| **Verte** (libre) | `SAFE_AREA` (remplace `OFFICE`) | Bureaux, base vie, cantine, parking visiteurs, cheminement piéton protégé | Libre | Aucun |
| **Jaune** (chantier général) | `CONSTRUCTION` | Aire de travail courante, stockage, gros œuvre au sol | Personnel du chantier | Casque + gilet HV |
| **Orange** (engins et circulation) | `VEHICLE_AREA` / `MACHINE_AREA` | Pistes, aire de manœuvre, zone de chargement, centrale à béton | Personnel du chantier, piétons uniquement dans les couloirs | Casque + gilet HV ; distance minimale aux engins |
| **Rouge** (travaux critiques) | `CRITICAL_AREA` | Travail en hauteur, échafaudage, bord de fouille, tranchée, levage, espace confiné | **Personnes habilitées** (permis de travail actif), nombre limité | Casque + gilet + **harnais** en hauteur ; balisage des trous |
| **Noire** (exclusion) | `EXCLUSION_AREA` | Sous une charge levée, rayon de giration d'une grue, zone de tir, tranchée non étayée | **Personne**, sauf permis spécifique et horaire | Sans objet : toute présence est un incident |

On ajoute deux types de **zones dynamiques**, calculées à chaque image et non dessinées :
- **Halo d'engin** : cercle de *R* mètres autour de chaque `machinery` / `vehicle` détecté (par défaut 5 m, ou 3 m pour un véhicule léger). Un piéton dans le halo correspond à la règle `PERSON_NEAR_VEHICLE`.
- **Zone de chute** : projection au sol sous une charge, une nacelle ou un échafaudage détecté (phase 2, quand le modèle saura détecter ces objets).

### 4.2 Matrice zones × règles

✓ = règle active, ✗ = inactive, ○ = active seulement si configurée (horaire, permis, nombre max).

| Règle (`rule_id`) | Verte | Jaune | Orange | Rouge | Noire |
|---|---|---|---|---|---|
| HSE-ENV-001 Feu / fumée | ✓ | ✓ | ✓ | ✓ | ✓ |
| HSE-PPE-001 Sans casque | ✗ | ✓ | ✓ | ✓ | ✗ (déjà incident) |
| HSE-PPE-002 Sans gilet | ✗ | ✓ | ✓ | ✓ | ✗ |
| HSE-ZONE-001 Présence interdite | ✗ | ✗ | ○ piéton hors couloir | ○ sans permis | ✓ |
| HSE-ZONE-002 Piéton trop près d'un engin | ✗ | ✓ | ✓ | ✓ | ✓ |
| HSE-ZONE-003 Nombre max de personnes *(nouvelle)* | ✗ | ✗ | ✗ | ○ | ✗ |
| HSE-ZONE-004 Hors horaire autorisé *(nouvelle)* | ✗ | ○ | ○ | ○ | ○ |
| HSE-HOLE-001 Trou non balisé | ✓ (un trou en zone verte est grave) | ✓ | ✓ | ✓ | ✓ |
| HSE-HEIGHT-001/002 Hauteur sans harnais | ✗ | ✓ | ✓ | ✓ | ✓ |
| HSE-ZONE-005 Engin en zone piétonne *(nouvelle)* | ✓ | ✗ | ✗ | ○ | ✓ |

**Score de risque de base** (ajouté au `base_risk` de la règle, via `zone_modifiers`) : Verte 0, Jaune 15, Orange 20, Rouge 30, Noire 40. On garde les seuils du contrat (INFO < 25, MEDIUM < 50, HIGH < 75, CRITICAL ≥ 75).

### 4.3 Points d'entrée (portiques)

Les acteurs du marché vérifient les EPI **au point d'entrée** de la zone, et c'est le cas le plus fiable : la personne est proche de la caméra, de face, et l'éclairage est maîtrisé. On propose un type `ENTRY_GATE` (un portique entre la zone verte et la zone jaune) :
- la caméra du portique vérifie casque + gilet à chaque passage ;
- en cas d'écart, il y a un **signal local immédiat** (voyant rouge et bip) ; c'est un rappel, pas un incident ;
- s'il y a un badge (IoT), le contrôle est lié au badge, ce qui permet des statistiques par équipe sans reconnaissance faciale.

---

## 5. Côté IA : comment la zone est appliquée à la détection

### 5.1 Principe

```
image
  └─► YOLO (inchangé : person, helmet, no_helmet, vest, no_vest, machinery, vehicle, hole, …)
        └─► spatial.py
              1. associer les EPI à chaque personne (existant)
              2. NOUVEAU : point au sol de chaque personne → zone(s) qui le contiennent
                           → zone retenue = la plus restrictive (Noire > Rouge > Orange > Jaune > Verte)
              3. NOUVEAU : point au sol → coordonnées en mètres (homographie de la caméra)
              4. distances en mètres : personne ↔ engin, personne ↔ trou, halo dynamique
        └─► rule_engine.py
              pour chaque personne : règles actives = règles de SA zone (type + surcharges zone_id)
                                     × horaire en cours × permis actifs
              drapeaux *_REQUIRED = matrice EPI de SA zone
        └─► risk_engine.py : base_risk + bonus de SA zone + activité + durée
        └─► alert_engine.py : incident par (règle, caméra, zone_id), alerte IoT de la zone
```

Le changement clé consiste à passer d'un `ZoneContext` **par image** à un `ZoneContext` **par personne**.

### 5.2 Nouveau format `site_zones.json` (v2)

```json
{
  "version": "2.0",
  "config_version": "2026-12-09T22:00:00Z#7",
  "site_id": "site-001",
  "timezone": "Africa/Kinshasa",
  "zone_types": {
    "SAFE_AREA":      { "level": 0, "required_ppe": [],                         "risk_bonus": 0  },
    "CONSTRUCTION":   { "level": 1, "required_ppe": ["helmet", "safety_vest"],  "risk_bonus": 15 },
    "VEHICLE_AREA":   { "level": 2, "required_ppe": ["helmet", "safety_vest"],  "risk_bonus": 20,
                        "pedestrian_only_in": ["couloir-pieton-A"] },
    "CRITICAL_AREA":  { "level": 3, "required_ppe": ["helmet", "safety_vest"],  "risk_bonus": 30,
                        "height_requires": ["harness"], "permit_required": true },
    "EXCLUSION_AREA": { "level": 4, "required_ppe": [],                         "risk_bonus": 40,
                        "presence_forbidden": true }
  },
  "dynamic_zones": {
    "vehicle_halo_m": { "machinery": 5.0, "vehicle": 3.0 },
    "hole_halo_m": 2.0
  },
  "cameras": {
    "safesite-device-001": {
      "default_zone_id": "z-chantier-nord",
      "image_size_ref": [640, 480],
      "ground_calibration": {
        "image_points":  [[0.12, 0.95], [0.88, 0.95], [0.70, 0.45], [0.30, 0.45]],
        "ground_points_m": [[0, 0], [8, 0], [8, 15], [0, 15]]
      },
      "zones": [
        { "zone_id": "couloir-pieton-A", "type": "SAFE_AREA",
          "polygon": [[0.00, 0.70], [0.15, 0.70], [0.15, 1.00], [0.00, 1.00]] },
        { "zone_id": "z-chantier-nord", "type": "CONSTRUCTION",
          "polygon": [[0.15, 0.40], [0.60, 0.40], [0.60, 1.00], [0.15, 1.00]] },
        { "zone_id": "z-fouille-1", "type": "CRITICAL_AREA",
          "polygon": [[0.60, 0.40], [1.00, 0.40], [1.00, 1.00], [0.60, 1.00]],
          "max_persons": 3,
          "schedule": [{ "days": "mon-sat", "from": "07:00", "to": "17:00" }],
          "outside_schedule": "EXCLUSION_AREA" }
      ]
    }
  },
  "permits": [
    { "permit_id": "PTW-2026-118", "zone_id": "z-fouille-1", "type": "excavation",
      "valid_from": "2026-12-10T07:00:00+01:00", "valid_to": "2026-12-10T17:00:00+01:00",
      "badge_ids": ["B-0042", "B-0057"] }
  ]
}
```

Les règles de lecture :
- **Polygones normalisés 0-1** (déjà le cas), dessinés sur une capture de la caméra. Hors de tout polygone, c'est `default_zone_id` qui s'applique.
- **Chevauchement** : c'est la zone de plus haut `level` qui gagne. Un couloir piéton tracé *dans* la zone orange doit donc être Vert **et** exclu de la zone orange (polygone avec trou, ou zone orange découpée).
- **Horaire** : hors plage, la zone prend le type `outside_schedule`. Une fouille la nuit devient ainsi une zone d'exclusion.
- **Permis** : un permis actif sur la zone lève `HSE-ZONE-001` (présence) mais **jamais** les règles EPI. Sans badge IoT, le permis vaut pour toute présence pendant sa validité, avec un nombre max de personnes.

### 5.3 Distances en mètres : la calibration au sol

Aujourd'hui, « proche d'un engin » signifie « écart inférieur à une hauteur de personne en pixels ». Cette mesure est fausse en perspective : une personne au fond de l'image paraît proche de tout.

On propose une **homographie sol** par caméra : 4 points marqués au sol (piquets ou plots), dont la position en mètres est mesurée au ruban une seule fois à l'installation. Avec `cv2.getPerspectiveTransform` (OpenCV, déjà installé), on convertit le point au sol de chaque personne et de chaque engin en mètres. La règle « piéton à moins de 5 m d'une pelle » devient alors littérale. Le coût CPU est négligeable sur le Raspberry Pi.

Limites à documenter : il faut un sol à peu près plan ; on prend le point au sol de l'engin au bas de sa boîte, ce qui sous-estime sa taille, donc on ajoute la moitié de la largeur de la boîte convertie en mètres ; si la caméra bouge, il faut recalibrer. On garde le mode « pixels » comme repli quand la caméra n'est pas calibrée.

### 5.4 Fiabilité : ce que l'IA n'affirme pas

- EPI **unknown** (personne trop petite, tête coupée, contre-jour) : **pas d'incident**, seulement un compteur « non vérifiable » par zone. Si ce compteur est élevé, la caméra est mal placée.
- **Confirmation temporelle** (existante) : 3 images pour un EPI, 2 pour une présence en zone noire. Le feu reste immédiat.
- **Durée** : en zone orange, un piéton qui traverse en 2 s le couloir prévu n'est pas un incident ; un piéton qui reste 10 s dans le halo d'un engin en est un.
- **Zones masquées** : la route publique, les riverains et l'intérieur des bureaux sont exclus de l'analyse (respect de la vie privée et moins de fausses alertes).
- **Aucune reconnaissance faciale.** L'identité vient uniquement du badge IoT, quand il existe.

### 5.5 Modifications de code IA (estimées)

| Fichier | Changement |
|---|---|
| `core/spatial.py` | `assign_zone(person, camera_zones)` → `zone_id`, `zone_type` par personne ; `ground_m(point)` via homographie ; halo d'engin en mètres ; comptage des personnes par zone |
| `pipeline.py` | `zone_for()` renvoie la liste des zones de la caméra (et plus une seule) ; chargement de `site_zones.json` v2 avec compatibilité v1 |
| `core/rule_engine.py` | `_applies(rule, subject_zone)` par sujet ; drapeaux `*_REQUIRED` issus de la zone de la personne ; nouvelles conditions `OUTSIDE_SCHEDULE`, `NO_ACTIVE_PERMIT`, `MAX_PERSONS_EXCEEDED`, `PEDESTRIAN_OUTSIDE_CORRIDOR` |
| `core/risk_engine.py` | `risk_bonus` lu dans `zone_types` |
| `core/contracts.py` | `detection.objects[].zone_id` et `distance_m` (optionnels, rétrocompatibles) ; `incident.zone_id` = zone de la personne |
| `service/server.py` | `GET /api/v1/ia/config` (version en cours) ; tirage de la config depuis le backend au démarrage puis toutes les N minutes ; `latest.jpg` sert de fond pour l'éditeur de zones |
| `tests/` | Cas réels : même image, deux personnes, une en zone verte sans casque (aucun incident), une en zone jaune sans casque (incident) |

---

## 6. Côté Fullstack : le backend devient la source de vérité

### 6.1 Données (tables proposées)

- `sites` (id, nom, fuseau horaire)
- `zones` (id, site_id, nom, type, max_persons, couleur)
- `zone_schedules` (zone_id, jours, de, à, type_hors_horaire)
- `cameras` (device_id, site_id, calibration_sol, image_ref)
- `camera_zone_polygons` (device_id, zone_id, polygone normalisé) : une zone peut couvrir plusieurs caméras
- `ppe_matrix` (zone_type, epi, obligatoire)
- `rules_overrides` (zone_id, rule_id, enabled, seuils)
- `permits` (id, zone_id, type, début, fin, badges, émetteur, statut)
- `config_versions` (site_id, version, hash, publiée_par, publiée_le) : chaque publication crée une version, et la restauration d'une version précédente reste possible

### 6.2 Endpoints à ajouter au contrat (proposition)

| Méthode | Route | Rôle |
|---|---|---|
| GET | `/devices/{device_id}/config` | L'IA récupère sa config (zones, calibration, matrice EPI, permis du jour). Réponse 304 si `If-None-Match: <hash>` correspond. |
| PUT | `/sites/{site_id}/zones` | Publication par le responsable HSE (crée une `config_version`) |
| POST | `/permits` · PATCH `/permits/{id}` | Ouverture et clôture d'un permis de travail |
| PATCH | `/incidents/{id}/status` (existant) | Ajouter `review: confirmed / false_positive` et `corrective_action` : c'est le retour terrain qui sert à réentraîner le modèle |
| GET | `/stats/zones?from=&to=` | Écarts par zone, heure et type, pour le tableau de bord |

### 6.3 Écrans utiles au responsable HSE

1. **Éditeur de zones** : capture de la caméra (`/api/v1/ia/camera/latest.jpg`), dessin des polygones, choix du type, aperçu en couleur. Saisie des 4 points de calibration avec leurs distances.
2. **Tableau de bord par zone** : carte du site, nombre d'écarts par zone et par jour, carte de chaleur horaire, top 3 des écarts.
3. **File d'incidents** : preuve image, zone, niveau ; actions acquitter, confirmer, faux positif, action corrective.
4. **Permis de travail** : création, badges autorisés, fin automatique.
5. **Rapport hebdomadaire** (PDF) pour le comité de sécurité et d'hygiène.

---

## 7. Côté IoT

| Besoin | Proposition |
|---|---|
| Caméras | Une caméra fixe par grande zone, à 3-5 m de haut, inclinée vers le bas (personnes vues en entier, pieds visibles, ce qui est indispensable pour le point au sol). Éviter le contre-jour (pas de caméra face au soleil couchant). ESP32-CAM possible pour un portique, mais une caméra USB/IP 720p est préférable pour les zones larges. |
| Alerte locale par zone | Gyrophare et sirène **dans la zone concernée**, pilotés par l'IA en moins de 1 s, même sans backend. Niveau HIGH : flash orange ; CRITICAL : flash rouge et sirène. |
| Portique d'entrée | Lecteur RFID/NFC de badge et voyant vert/rouge relié au contrôle EPI de la caméra du portique |
| Réveil / économie | PIR pour lancer l'analyse uniquement quand il y a du mouvement (zones peu fréquentées, nuit) |
| Engins | Phase 2 : balise BLE ou UWB sur les engins (« engin en marche ») pour activer le halo seulement quand l'engin travaille |
| Santé du système | `POST /devices/heartbeat` (existant au contrat) : CPU, température, FPS, caméra OK, version de la config, avec alerte si une caméra est aveugle depuis plus de 5 min |

---

## 8. Exemples concrets

| Situation | Zone de la personne | Ce que fait SafeSite |
|---|---|---|
| Visiteur sans casque devant le bureau | Verte | Rien. Aucune règle EPI dans cette zone. |
| Maçon sans casque sur l'aire de travail, 3 images de suite | Jaune | Incident `missing_helmet`, risque 60 + 15 = 75 → **CRITICAL** selon le contrat. *À ajuster : on propose base 50 pour le casque, ce qui donne HIGH (65), plus un bonus de durée.* |
| Piéton dans le couloir piéton à 4 m d'une pelle | Verte (couloir) | Rien : le couloir est protégé par une barrière. |
| Piéton hors couloir à 3 m d'une pelle pendant 5 s | Orange + halo | `PERSON_NEAR_VEHICLE` **CRITICAL**, gyrophare de la zone et alerte au tableau de bord. |
| Ouvrier sans permis au bord de la fouille à 10 h | Rouge | `restricted_zone_entry` HIGH. Avec un permis actif : rien pour la présence, mais le casque et le gilet restent contrôlés. |
| Personne dans la fouille à 20 h | Rouge → Noire (hors horaire) | `restricted_zone_entry` **CRITICAL** et sirène. |
| Trou sans balise près du parking | Verte | `unprotected_hole` HIGH : un danger en zone libre est plus grave, pas moins. |
| 5 personnes dans une zone `max_persons: 3` | Rouge | Incident `max_persons_exceeded` MEDIUM. |

---

## 9. Comment démarrer (plan en 5 étapes)

| Étape | Qui | Contenu | Résultat vérifiable |
|---|---|---|---|
| **1. Atelier zonage** (1 semaine) | IA + Fullstack + IoT + **un responsable HSE** | Valider les 5 niveaux, la matrice EPI et les distances (5 m / 3 m / 2 m). Faire le plan du site pilote avec ses zones. Fixer les noms `incident_type` (contrat ou README). | Contrat SAFESITE-INT-001 v1.1 avec section « Zones » |
| **2. IA multi-zones** (1-2 semaines) | Pôle IA | `site_zones.json` v2, zone par personne, homographie, nouvelles règles, tests sur **images réelles du PC** (env `learning`) | Une image avec deux personnes dans deux zones donne deux décisions différentes |
| **3. Config depuis le backend** (2 semaines) | Fullstack + IA | Tables, `GET /devices/{id}/config`, éditeur de polygones, publication versionnée | Une zone dessinée dans le dashboard est appliquée par l'IA en moins de 5 min, sans redémarrage |
| **4. Alertes IoT par zone** (2 semaines) | IoT + IA | Gyrophare par zone, portique badge, heartbeat | Alerte locale en moins de 1 s, backend coupé |
| **5. Pilote terrain** (4 semaines) | Tous + HSE du chantier | 2-3 caméras, revue quotidienne des incidents (confirmé / faux positif) | Indicateurs mesurés (section 10) ; les faux positifs alimentent le dataset v2 |

---

## 10. Comment savoir si ça marche dans le monde réel

- **Précision** des incidents confirmés par le responsable HSE : cible ≥ 85 %.
- **Faux positifs par caméra et par jour** : cible < 5. Au-delà, le système est ignoré.
- **Délai alerte locale** : < 1 s. **Délai dashboard** : < 5 s en ligne.
- **Taux « non vérifiable »** par zone : < 20 %, sinon il faut déplacer la caméra.
- **Tendance** : baisse du nombre d'écarts par zone après 4 semaines. C'est le vrai indicateur pour le client.
- **Disponibilité** : caméras actives plus de 95 % des heures de travail (heartbeat).

---

## 11. Décisions à prendre ensemble

1. Les 5 niveaux et leurs noms (`SAFE_AREA` remplace-t-il `OFFICE` ?).
2. Le `base_risk` de l'absence de casque (60 aujourd'hui, donc CRITICAL dès qu'on est en zone jaune avec le bonus de 15).
3. Les distances de halo par type d'engin.
4. Le mécanisme d'autorisation : badge RFID ou simple permis par zone sans identité.
5. Qui est propriétaire de la config : le backend (proposé), avec copie locale de secours sur le Pi.
6. La durée de conservation des images de preuve et les zones masquées (vie privée).

---

## Sources

- Intenseye, Area Controls : https://intenseye.com/core-ai/area-controls
- Intenseye, bibliothèque de détections : https://www.intenseye.com/detection-library/
- Comparatif Intenseye / Protex AI / viAct : https://voxelai.com/industry-insights/intenseye-vs-protex-ai-vs-viact
- Roboflow, surveillance des zones de sécurité : https://roboflow.com/ai/safety-zone-monitoring
- Ultralytics, vision par ordinateur et EPI : https://www.ultralytics.com/blog/computer-vision-workplace-safety-ppe
- HSE UK, séparer piétons et véhicules : https://hse.gov.uk/workplacetransport/separating.htm
- HSE UK, engins et véhicules sur chantier : https://HSE.gov.uk/construction/safetytopics/mobileplant.htm
- Balfour Beatty, HSF-RM-0047A zones d'interface personnes / engins : https://www.balfourbeatty.com/media/0y4bfk3a/hsf-rm-0047a-people-vehicle-plant-interface-zones.pdf
- Gouvernement UK, B3 Plant Person Interface : https://assets.publishing.service.gov.uk/media/5a75795540f0b6360e47466a/B3_Plant_Person_Interface_January_2015.pdf
- WageIndicator RDC, santé et sécurité au travail : https://wageindicator.org/fr-cd/travail-au-congo/droit-du-travail/sante-et-securite
- INRS, protection individuelle : https://www.inrs.fr/demarche/protection-individuelle.html
- Documents internes : contrat SAFESITE-INT-001, Document 02 (taxonomie des risques HSE, famille ZONE-01 à ZONE-05), Document 07 (moteur de règles), Document 08 (Risk Engine).

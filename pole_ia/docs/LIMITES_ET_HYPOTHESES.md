# Limites connues et hypothèses — pôle IA (état au 25/11/2026)

Principe de la roadmap : ne présenter aucune performance comme acquise avant de l'avoir mesurée.

## 1. Modèle de détection

| Point | État |
|---|---|
| Modèle en service | YOLOv8n baseline, 10 classes Construction-Site-Safety (Roboflow) |
| Précision mesurée | mAP@50 ≈ 0,84-0,87 sur casque / gilet / personne — **split de validation Roboflow**, pas un jeu indépendant |
| Classes absentes | `fire`, `smoke`, `hole`, `ladder`, `scaffold`, `harness`, `barrier` |
| Conséquence | les règles feu/fumée, trou et hauteur sont **codées et testées** (faux détecteur) mais **inactives** avec le modèle actuel |
| INT8 | 3,7 Mo, ~2× plus rapide sur CPU x86. Calibré sur 4 images seulement : **recalibrer avec 100-300 images de chantier** avant usage terrain, puis comparer avec `tools/evaluate.py` |

## 2. Décision HSE

* Seuil de confiance des règles : 0,60 (Document 07 : 0,75), à recalibrer en phase 6.
* La confirmation temporelle (3 images / 5 s) suppose que le dispositif envoie plusieurs images
  successives après un réveil PIR. Avec une seule image par réveil, aucun incident EPI n'est confirmé :
  **à valider avec le pôle IoT** (sinon passer `minimum_frames` à 1 dans `local_rules.json`).
* La confirmation se fait par (règle, dispositif, zone), pas par personne : il n'y a pas encore de
  suivi d'identité (tracking).
* Une tête nue détectée sans boîte « personne » crée un sujet (scènes serrées). Cela peut produire
  un faux positif si le modèle confond une tête avec un autre objet.
* Personne coupée par le bord haut de l'image : tête considérée non visible → pas d'incident casque.
* Zones interdites : polygones en coordonnées image (0-1) **par caméra**. Une caméra qui bouge
  (lunettes, caméra portée) rend les polygones faux : cas d'usage à revoir avec l'IoT.
* Travail en hauteur : déduit de la position des pieds sur la partie haute d'une échelle ou d'un
  échafaudage. Sans harnais détectable → « vérification humaine » (pas d'alarme).
* La distance réelle (mètres) n'est pas connue : les proximités sont relatives à la taille de la personne.

## 3. Analyse de scène (CLIP)

* Module prêt (`core/scene_analyzer.py`), **désactivé** tant que les fichiers CLIP ne sont pas
  présents dans `models/`. Il ne tourne que sur les scènes ambiguës et ne remplace jamais YOLO.
* Évaluation à faire : ViT-B/32 (~350 Mo, estimé > 1 s par image sur Pi 4) vs MobileCLIP-S0 (plus léger).
  Recommandation actuelle : **ne pas l'intégrer au MVP** tant qu'un gain mesuré n'est pas démontré
  sur les cas « hauteur » et « trou ». Script de préparation : `tools/build_clip_prompts.py`
  (non exécuté : nécessite torch et un téléchargement).

## 4. Intégration

* Les performances Raspberry Pi 4 ne sont **pas encore mesurées** (benchmark fait sur une machine
  de développement x86, 4 cœurs). Le script d'installation lance le benchmark sur le Pi.
* Température / bridage : lus par `/health` et `tools/benchmark.py --duration`, uniquement sur le Pi.
* Le backend utilisé pour les tests est un **backend de test** du pôle IA, pas celui du Fullstack.
* Le canal d'alerte directe vers l'IoT (`iot_fallback`) attend l'URL réelle du dispositif.
* Pas d'authentification sur le service IA (réseau local). Jeton prévu côté client backend
  (`SAFESITE_API_TOKEN`).

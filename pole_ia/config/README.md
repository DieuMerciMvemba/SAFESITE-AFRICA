# Configuration HSE & Paramètres (`pole_ia/config`)

Ce dossier héberge les fichiers de configuration déclaratifs (JSON ou YAML). 

Leur rôle fondamental est de **décorréler la logique de code de la politique de sécurité du site**, permettant d'ajuster les règles sans avoir à modifier le pipeline algorithmique.

---

## 1. Fichiers Prévus

### 📄 `rules_hse.json` — Catalogue des Règles HSE
Définit chaque règle évaluable par le `rule_engine.py` :
* Identifiant de règle (ex: `HSE-PPE-001` pour l'absence de casque, `HSE-PPE-002` pour le gilet).
* Gravité de base (`base_severity`).
* Classes requises et conditions d'infraction.
* Actions minimales requises.

### 📄 `risk_matrix.json` — Matrice et Seuils du Risk Engine
Paramètre le comportement de calcul du `risk_engine.py` :
* Seuils officiels des 4 niveaux :
  * `INFO` : 0 à 24
  * `MEDIUM` : 25 à 49
  * `HIGH` : 50 à 74
  * `CRITICAL` : 75 à 100
* Coefficients pondérateurs (poids de la confiance de détection, multiplicateurs contextuels).

### 📄 `site_zones.json` — Zones du Chantier
Permet de configurer les zones spécifiques à un chantier pilote :
* Zones où le port de certains EPI est obligatoire.
* Zones interdites d'accès (polygones d'exclusion pour la règle `restricted_zone_intrusion`).


# Plan de Validation & Tests (`pole_ia/tests`)

Ce dossier assure la fiabilité et la conformité continue du Pôle IA par rapport aux exigences du **Document 10 (Plan de Validation IA)**.

---

## 1. Objectifs de Test

Conformément au contrat et aux spécifications, aucun composant n'est considéré comme terminé sans validation automatisée :
1. **Conformité des Schémas JSON** : Vérifier que chaque détection et incident généré respecte strictement le contrat `SAFESITE-INT-001`.
2. **Précision Algorithmique** :
   * Validation de l'association spatiale (casque bien associé au haut du corps).
   * Vérification des règles HSE et de la matrice de risque (calcul exact du score 0-100).
3. **Robustesse & Performance** :
   * Mesure de la latence de traitement bout-en-bout.
   * Comportement face à des images dégradées (flou, sous-exposition, surexposition).
4. **Zéro Régression** : Exécution systématique avant toute mise à disposition aux autres pôles (IoT et Fullstack).

---

## 2. Exécution des Tests

Les tests s'exécutent avec le runner standard Python :
```bash
python -m unittest discover -s pole_ia/tests
```


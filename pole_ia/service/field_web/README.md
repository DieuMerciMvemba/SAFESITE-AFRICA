# Application terrain (version 1)

Le superviseur crée une tâche, le technicien la suit sur son téléphone, le superviseur valide.

```bash
export SAFESITE_SOP_SUPERVISOR_KEY=choisir-une-cle-longue   # obligatoire
python -m pole_ia.service.server --port 5001
```

- Superviseur : `http://<IP_DU_PC>:5001/terrain/superviseur`
- Technicien : `http://<IP_DU_PC>:5001/terrain/` (téléphone sur le même Wi-Fi, avec le code de la tâche)

Les procédures sont lues dans `pole_ia/sop/rules/` (documents internes, hors dépôt). Si ce
dossier est vide, seule la procédure inventée `DEMO-EXCAVATION` est proposée.

Les tâches et les photos sont enregistrées dans `pole_ia/outbox/field/`.

## Limites de la version 1

- Essai sur réseau local uniquement : pas de HTTPS ni de comptes individuels. Ne pas exposer sur Internet.
- Le téléphone doit rester connecté au PC ou au Raspberry Pi (pas de mode hors ligne sur le téléphone).
- Le service n'est pas relié aux comptes ni aux ouvriers du backend.
- L'IA ne reconnaît que la personne, le casque et le gilet, et se trompe : le superviseur tranche.
- Procédures et évaluation des risques à valider par le HSE.

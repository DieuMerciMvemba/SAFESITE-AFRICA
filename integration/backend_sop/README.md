# Module SOP pour le Backend (NestJS)

Reçoit et expose les événements du moteur de séquence. À copier dans le dépôt Backend :
aucun fichier existant n'est remplacé.

1. Copier `src/sop/` dans `src/sop/`.
2. Ajouter le contenu de `prisma/sop_event.prisma` à la fin de `prisma/schema.prisma`.
3. Copier `prisma/migrations/20261231000000_add_sop_events/` dans `prisma/migrations/`.
4. Dans `src/app.module.ts` : `import { SopModule } from './sop/sop.module';`
   puis ajouter `SopModule` à `imports`.
5. `npx prisma generate && npx prisma migrate deploy`

| Route | Accès | Rôle |
|---|---|---|
| `POST /api/v1/sop/events` | `X-Device-Id` + `X-Device-Secret` | réception depuis le Pi, idempotente sur `event_id` |
| `GET /api/v1/sop/events?session_id=&device_id=&event_type=&limit=` | ADMIN, SUPERVISOR (ses chantiers) | journal |
| `POST /api/v1/sop/sessions/<id>/actions` `{action, step_id, reason?}` | ADMIN, SUPERVISOR | `approve`, `reject`, `waive`, `abort` : transmis au Pi |
| `GET /api/v1/sop/commands/<id>` | ADMIN, SUPERVISOR | la décision a-t-elle été appliquée (`SUCCEEDED` / `FAILED` + motif) |

Testé avec le Backend reçu (PostgreSQL 16) : événements acceptés, doublon reconnu,
401 sans jeton, 403 pour un opérateur, point d'arrêt levé depuis l'API et appliqué par le Pi.

Pas encore fait : diffusion temps réel (Socket.IO) et écran dans le Dashboard.

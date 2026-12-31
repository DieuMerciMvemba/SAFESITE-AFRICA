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

Testé avec le Backend reçu (PostgreSQL 16) : compilation, migration, 25 événements
d'une session réelle acceptés, doublon reconnu, 401 sans jeton, 403 pour un opérateur.

Pas encore fait : diffusion temps réel (Socket.IO) et validation d'un point d'arrêt
depuis le Dashboard vers le Pi.

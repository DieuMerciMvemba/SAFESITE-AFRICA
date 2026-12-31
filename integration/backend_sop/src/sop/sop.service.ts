import { Injectable, NotFoundException } from '@nestjs/common';
import { Prisma, UserRole } from '@prisma/client';
import { randomUUID } from 'crypto';
import { PrismaService } from '../prisma/prisma.service';
import { CreateSopEventDto } from './dto/create-sop-event.dto';
import { QuerySopEventsDto } from './dto/query-sop-events.dto';
import { SopActionDto } from './dto/sop-action.dto';

type Actor = { id: string; role: UserRole };

@Injectable()
export class SopService {
  constructor(private readonly prisma: PrismaService) {}

  /** Idempotent sur event_id : le pôle IA renvoie un événement tant qu'il n'a pas de réponse. */
  async record(dto: CreateSopEventDto) {
    // Le chantier vient du Pi enregistré, jamais de celui déclaré dans le message.
    const device = await this.prisma.raspberryPi.findUnique({ where: { device_id: dto.device_id } });
    const data: Prisma.SopEventCreateInput = {
      event_id: dto.event_id,
      event_type: dto.event_type,
      session_id: dto.session_id,
      procedure_id: dto.procedure_id,
      step_id: dto.step_id,
      device_id: dto.device_id,
      site_id: device?.site_id ?? null,
      zone_id: dto.location.zone_id,
      occurred_at: new Date(dto.timestamp),
      source: dto.source,
      actor_id: dto.actor?.id ?? null,
      actor_role: dto.actor?.role ?? null,
      risk_score: dto.risk.score,
      risk_level: dto.risk.level,
      risk_rule_id: dto.risk.rule_id,
      message: dto.message,
      image_id: dto.evidence.image_id,
      detection_id: dto.evidence.detection_id,
      details: dto.details as Prisma.InputJsonValue,
    };
    const result = await this.prisma.sopEvent.createMany({ data: [data], skipDuplicates: true });
    return { success: true, event_id: dto.event_id, status: result.count ? 'recorded' : 'already_recorded' };
  }

  async list(query: QuerySopEventsDto, actor: Actor) {
    const where: Prisma.SopEventWhereInput = {
      session_id: query.session_id,
      device_id: query.device_id,
      event_type: query.event_type,
    };
    const sites = await this.permittedSites(actor);
    if (sites) where.site_id = { in: sites };
    const events = await this.prisma.sopEvent.findMany({
      where, orderBy: [{ occurred_at: 'desc' }, { received_at: 'desc' }], take: query.limit ?? 100,
    });
    return { success: true, events };
  }

  /** Met la décision dans la file de commandes du Pi (GET /devices/commands/pending). */
  async act(sessionId: string, dto: SopActionDto, actor: Actor) {
    const sites = await this.permittedSites(actor);
    const session = await this.prisma.sopEvent.findFirst({
      where: { session_id: sessionId, ...(sites ? { site_id: { in: sites } } : {}) },
      select: { device_id: true },
    });
    if (!session) throw new NotFoundException('Session SOP introuvable sur votre périmètre.');
    const command = await this.prisma.deviceCommand.create({ data: {
      id: randomUUID(), device_id: session.device_id, type: 'SOP_ACTION',
      payload: { session_id: sessionId, action: dto.action, step_id: dto.step_id ?? null,
        reason: dto.reason ?? null, actor_id: actor.id },
      expires_at: new Date(Date.now() + 5 * 60000),
    } });
    await this.prisma.auditLog.create({ data: { user_id: actor.id, action: 'SOP_ACTION', resource: 'SopSession',
      record_id: sessionId, details: { action: dto.action, step_id: dto.step_id ?? null } } });
    return { success: true, command_id: command.id, status: command.status };
  }

  async command(commandId: string, actor: Actor) {
    const sites = await this.permittedSites(actor);
    const command = await this.prisma.deviceCommand.findFirst({
      where: { id: commandId, type: 'SOP_ACTION', ...(sites ? { device: { site_id: { in: sites } } } : {}) },
      select: { id: true, status: true, error: true, expires_at: true, completed_at: true },
    });
    if (!command) throw new NotFoundException('Commande introuvable sur votre périmètre.');
    const expired = command.status === 'PENDING' && command.expires_at.getTime() <= Date.now();
    return { success: true, command: { ...command, status: expired ? 'EXPIRED' : command.status } };
  }

  /** undefined = tous les chantiers (ADMIN). */
  private async permittedSites(actor: Actor): Promise<string[] | undefined> {
    if (actor.role === UserRole.ADMIN) return undefined;
    const user = await this.prisma.user.findUnique({
      where: { id: actor.id }, select: { supervised_sites: { select: { id: true } } },
    });
    return user?.supervised_sites.map((site) => site.id) ?? [];
  }
}

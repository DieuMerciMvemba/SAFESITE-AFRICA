import { Injectable } from '@nestjs/common';
import { Prisma, UserRole } from '@prisma/client';
import { PrismaService } from '../prisma/prisma.service';
import { CreateSopEventDto } from './dto/create-sop-event.dto';
import { QuerySopEventsDto } from './dto/query-sop-events.dto';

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

  async list(query: QuerySopEventsDto, actor: { id: string; role: UserRole }) {
    const where: Prisma.SopEventWhereInput = {
      session_id: query.session_id,
      device_id: query.device_id,
      event_type: query.event_type,
    };
    if (actor.role !== UserRole.ADMIN) {
      const user = await this.prisma.user.findUnique({
        where: { id: actor.id }, select: { supervised_sites: { select: { id: true } } },
      });
      where.site_id = { in: user?.supervised_sites.map((site) => site.id) ?? [] };
    }
    const events = await this.prisma.sopEvent.findMany({
      where, orderBy: [{ occurred_at: 'desc' }, { received_at: 'desc' }], take: query.limit ?? 100,
    });
    return { success: true, events };
  }
}

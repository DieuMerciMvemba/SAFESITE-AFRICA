import { Body, Controller, Get, HttpCode, HttpStatus, Post, Query, Req, UseGuards } from '@nestjs/common';
import { UserRole } from '@prisma/client';
import { DeviceAuthGuard } from '../auth/device-auth.guard';
import { MachineAuth } from '../auth/public.decorator';
import { Roles } from '../auth/roles.decorator';
import { CreateSopEventDto } from './dto/create-sop-event.dto';
import { QuerySopEventsDto } from './dto/query-sop-events.dto';
import { SopService } from './sop.service';

@Controller('sop/events')
@Roles(UserRole.ADMIN, UserRole.SUPERVISOR)
export class SopController {
  constructor(private readonly sopService: SopService) {}

  /** POST /api/v1/sop/events : réception depuis le Raspberry Pi. */
  @Post()
  @MachineAuth()
  @UseGuards(DeviceAuthGuard)
  @HttpCode(HttpStatus.CREATED)
  record(@Body() dto: CreateSopEventDto) {
    return this.sopService.record(dto);
  }

  /** GET /api/v1/sop/events : journal pour le Dashboard, limité aux chantiers supervisés. */
  @Get()
  list(@Query() query: QuerySopEventsDto, @Req() request: { user: { id: string; role: UserRole } }) {
    return this.sopService.list(query, request.user);
  }
}

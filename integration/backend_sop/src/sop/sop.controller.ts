import { Body, Controller, Get, HttpCode, HttpStatus, Param, Post, Query, Req, UseGuards } from '@nestjs/common';
import { UserRole } from '@prisma/client';
import { DeviceAuthGuard } from '../auth/device-auth.guard';
import { MachineAuth } from '../auth/public.decorator';
import { Roles } from '../auth/roles.decorator';
import { CreateSopEventDto } from './dto/create-sop-event.dto';
import { QuerySopEventsDto } from './dto/query-sop-events.dto';
import { SopActionDto } from './dto/sop-action.dto';
import { SopService } from './sop.service';

@Controller('sop')
@Roles(UserRole.ADMIN, UserRole.SUPERVISOR)
export class SopController {
  constructor(private readonly sopService: SopService) {}

  /** POST /api/v1/sop/events : réception depuis le Raspberry Pi. */
  @Post('events')
  @MachineAuth()
  @UseGuards(DeviceAuthGuard)
  @HttpCode(HttpStatus.CREATED)
  record(@Body() dto: CreateSopEventDto) {
    return this.sopService.record(dto);
  }

  /** GET /api/v1/sop/events : journal pour le Dashboard, limité aux chantiers supervisés. */
  @Get('events')
  list(@Query() query: QuerySopEventsDto, @Req() request: { user: { id: string; role: UserRole } }) {
    return this.sopService.list(query, request.user);
  }

  /** POST /api/v1/sop/sessions/:sessionId/actions : décision d'un superviseur, transmise au Pi. */
  @Post('sessions/:sessionId/actions')
  @HttpCode(HttpStatus.ACCEPTED)
  act(@Param('sessionId') sessionId: string, @Body() dto: SopActionDto,
    @Req() request: { user: { id: string; role: UserRole } }) {
    return this.sopService.act(sessionId, dto, request.user);
  }

  /** GET /api/v1/sop/commands/:commandId : le Pi a-t-il appliqué la décision ? */
  @Get('commands/:commandId')
  command(@Param('commandId') commandId: string, @Req() request: { user: { id: string; role: UserRole } }) {
    return this.sopService.command(commandId, request.user);
  }
}

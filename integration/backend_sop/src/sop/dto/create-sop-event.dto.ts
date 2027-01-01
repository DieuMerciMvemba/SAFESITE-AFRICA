import { Type } from 'class-transformer';
import { Equals, IsDefined, IsIn, IsInt, IsISO8601, IsNotEmpty, IsNumber, IsObject, IsString, IsUUID,
  Max, Min, ValidateIf, ValidateNested } from 'class-validator';

export const SOP_EVENT_TYPES = [
  'session_started', 'precondition_confirmed', 'preconditions_met', 'step_completed',
  'approval_requested', 'step_approved', 'step_rejected', 'step_waived', 'step_out_of_order',
  'hold_point_violation', 'ppe_violation', 'ppe_restored', 'session_completed', 'session_aborted',
];

// Les champs sont toujours présents dans le JSON du pôle IA, mais peuvent valoir null.
const Nullable = () => ValidateIf((_object, value) => value !== null);

export class SopRiskDto {
  @IsInt() @Min(0) @Max(100) score: number;
  @IsIn(['INFO', 'MEDIUM', 'HIGH', 'CRITICAL']) level: string;
  @IsString() @IsNotEmpty() rule_id: string;
  @IsString() @IsNotEmpty() rule_version: string;
}

export class SopLocationDto {
  @IsString() @IsNotEmpty() site_id: string;
  @Nullable() @IsString() zone_id: string | null;
  @Nullable() @IsNumber() latitude: number | null;
  @Nullable() @IsNumber() longitude: number | null;
}

export class SopEvidenceDto {
  @Nullable() @IsString() detection_id: string | null;
  @Nullable() @IsString() image_id: string | null;
  @Nullable() @IsString() storage_uri: string | null;
}

export class SopActorDto {
  @IsString() @IsNotEmpty() id: string;
  @IsIn(['operator', 'supervisor']) role: string;
}

export class CreateSopEventDto {
  @Equals('1.0') schema_version: string;
  @IsUUID() event_id: string;
  @IsIn(SOP_EVENT_TYPES) event_type: string;
  @IsUUID() session_id: string;
  @IsString() @IsNotEmpty() procedure_id: string;
  @Nullable() @IsString() step_id: string | null;
  @IsString() @IsNotEmpty() device_id: string;
  @IsISO8601() timestamp: string;
  @IsIn(['camera', 'human', 'system']) source: string;
  @Nullable() @IsObject() @ValidateNested() @Type(() => SopActorDto) actor: SopActorDto | null;
  @IsDefined() @IsObject() @ValidateNested() @Type(() => SopRiskDto) risk: SopRiskDto;
  @IsDefined() @IsObject() @ValidateNested() @Type(() => SopLocationDto) location: SopLocationDto;
  @IsDefined() @IsObject() @ValidateNested() @Type(() => SopEvidenceDto) evidence: SopEvidenceDto;
  @IsString() @IsNotEmpty() message: string;
  @IsObject() details: Record<string, unknown>;
}

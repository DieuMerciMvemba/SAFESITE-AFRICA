import { Type } from 'class-transformer';
import { IsInt, IsOptional, IsString, Max, Min } from 'class-validator';

export class QuerySopEventsDto {
  @IsOptional() @IsString() session_id?: string;
  @IsOptional() @IsString() device_id?: string;
  @IsOptional() @IsString() event_type?: string;
  @IsOptional() @Type(() => Number) @IsInt() @Min(1) @Max(500) limit?: number;
}

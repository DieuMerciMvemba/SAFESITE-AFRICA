import { IsIn, IsOptional, IsString, MaxLength, ValidateIf } from 'class-validator';

export class SopActionDto {
  @IsIn(['approve', 'reject', 'waive', 'abort']) action: string;
  @ValidateIf((dto) => dto.action !== 'abort') @IsString() step_id?: string;
  @IsOptional() @IsString() @MaxLength(500) reason?: string;
}

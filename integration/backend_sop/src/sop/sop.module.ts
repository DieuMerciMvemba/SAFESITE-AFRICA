import { Module } from '@nestjs/common';
import { SopController } from './sop.controller';
import { SopService } from './sop.service';

@Module({
  controllers: [SopController],
  providers: [SopService],
})
export class SopModule {}

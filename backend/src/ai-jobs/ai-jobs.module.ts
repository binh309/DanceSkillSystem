import { Module } from '@nestjs/common';
import { ConfigModule } from '@nestjs/config';
import { PrismaModule } from '../prisma/prisma.module.ts';
import { AiArtifactsController } from './ai-artifacts.controller.ts';
import { AiJobsService } from './ai-jobs.service.ts';
import { AiJobsController } from './ai-jobs.controller.ts';

@Module({
    imports: [ConfigModule, PrismaModule],
    controllers: [AiArtifactsController, AiJobsController],
    providers: [AiJobsService],
    exports: [AiJobsService],
})
export class AiJobsModule {}

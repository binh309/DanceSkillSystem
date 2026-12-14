import { Module } from '@nestjs/common';
import { ConfigModule } from '@nestjs/config';
import { PrismaModule } from '../prisma/prisma.module.ts';
import { AiArtifactsController } from './ai-artifacts.controller.ts';
import { AiJobsService } from './ai-jobs.service.ts';

@Module({
    imports: [ConfigModule, PrismaModule],
    controllers: [AiArtifactsController],
    providers: [AiJobsService],
    exports: [AiJobsService],
})
export class AiJobsModule {}

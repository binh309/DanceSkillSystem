import { Controller, Get, NotFoundException, Param, Res } from '@nestjs/common';
import type { Response } from 'express';
import * as fs from 'fs';
import { PrismaService } from '../prisma/prisma.service.ts';

@Controller('ai-artifacts')
export class AiArtifactsController {
    constructor(private readonly prisma: PrismaService) {}

    @Get(':postId/pose3d.json')
    async getReferencePose(@Param('postId') postId: string, @Res() response: Response) {
        const artifact = await this.prisma.referenceArtifact.findUnique({ where: { postId } });
        if (!artifact || !fs.existsSync(artifact.pose3dPath)) {
            throw new NotFoundException('Reference pose is not available');
        }
        response.sendFile(artifact.pose3dPath);
    }
}

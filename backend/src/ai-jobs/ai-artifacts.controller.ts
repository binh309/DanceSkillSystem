import {
    Controller,
    ForbiddenException,
    Get,
    Headers,
    NotFoundException,
    Param,
    Res,
    UnauthorizedException,
} from '@nestjs/common';
import type { Response } from 'express';
import * as fs from 'fs';
import { PrismaService } from '../prisma/prisma.service.ts';

@Controller('ai-artifacts')
export class AiArtifactsController {
    constructor(private readonly prisma: PrismaService) {}

    private async requireUser(token?: string): Promise<{ id: string }> {
        const user = token
            ? await this.prisma.user.findFirst({
                  where: { token, status: 'ACTIVE' },
                  select: { id: true },
              })
            : null;
        if (!user) {
            throw new UnauthorizedException('Valid X-User-Token header is required');
        }
        return user;
    }

    private assertJobAccess(
        userId: string,
        job: { post: { ownerId: string }; referencePost: { ownerId: string } | null },
    ): void {
        if (job.post.ownerId !== userId && job.referencePost?.ownerId !== userId) {
            throw new ForbiddenException('You cannot access this AI report');
        }
    }

    @Get(':postId/pose3d.json')
    async getReferencePose(@Param('postId') postId: string, @Res() response: Response) {
        const artifact = await this.prisma.referenceArtifact.findUnique({ where: { postId } });
        if (!artifact || !fs.existsSync(artifact.pose3dPath)) {
            throw new NotFoundException('Reference pose is not available');
        }
        response.sendFile(artifact.pose3dPath);
    }

    @Get('jobs/:jobId/report.html')
    async getReportHtml(
        @Param('jobId') jobId: string,
        @Headers('x-user-token') token: string | undefined,
        @Res() response: Response,
    ) {
        const user = await this.requireUser(token);
        const job = await this.prisma.aiJob.findUnique({
            where: { id: jobId },
            include: {
                post: { select: { ownerId: true } },
                referencePost: { select: { ownerId: true } },
            },
        });
        if (!job?.reportHtmlPath || !fs.existsSync(job.reportHtmlPath)) {
            throw new NotFoundException('HTML report is not available');
        }
        this.assertJobAccess(user.id, job);
        response.sendFile(job.reportHtmlPath);
    }

    @Get('jobs/:jobId/report.zip')
    async getReportZip(
        @Param('jobId') jobId: string,
        @Headers('x-user-token') token: string | undefined,
        @Res() response: Response,
    ) {
        const user = await this.requireUser(token);
        const job = await this.prisma.aiJob.findUnique({
            where: { id: jobId },
            include: {
                post: { select: { ownerId: true } },
                referencePost: { select: { ownerId: true } },
            },
        });
        if (!job?.reportZipPath || !fs.existsSync(job.reportZipPath)) {
            throw new NotFoundException('ZIP report is not available');
        }
        this.assertJobAccess(user.id, job);
        response.download(job.reportZipPath, 'dance-skill-report.zip');
    }
}

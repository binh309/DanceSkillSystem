import {
    Controller,
    ForbiddenException,
    Get,
    Headers,
    NotFoundException,
    Param,
    UnauthorizedException,
} from '@nestjs/common';
import { PrismaService } from '../prisma/prisma.service.ts';

@Controller('ai-jobs')
export class AiJobsController {
    constructor(private readonly prisma: PrismaService) {}

    @Get('posts/:postId/latest')
    async getLatestForPost(
        @Param('postId') postId: string,
        @Headers('x-user-token') token?: string,
    ) {
        const user = token
            ? await this.prisma.user.findFirst({ where: { token, status: 'ACTIVE' } })
            : null;
        if (!user) {
            throw new UnauthorizedException('Valid X-User-Token header is required');
        }
        const post = await this.prisma.post.findUnique({ where: { id: postId } });
        if (!post) {
            throw new NotFoundException('Post not found');
        }
        const job = await this.prisma.aiJob.findFirst({
            where: { postId },
            orderBy: { createdAt: 'desc' },
            include: { referencePost: { select: { ownerId: true } } },
        });
        if (!job) {
            throw new NotFoundException('AI job has not started');
        }
        if (post.ownerId !== user.id && job.referencePost?.ownerId !== user.id) {
            throw new ForbiddenException('You cannot access this AI job');
        }
        const result = job.resultPayload as Record<string, unknown> | null;
        return {
            id: job.id,
            externalJobId: job.externalJobId,
            jobType: job.jobType,
            status: job.status,
            stage: job.stage,
            progress: job.progress,
            score: result?.score ?? null,
            summaryComment: result?.summaryComment ?? null,
            mistakes: result?.mistakes ?? [],
            timeline: result?.timeline ?? [],
            error: job.errorPayload,
            hasReportHtml: Boolean(job.reportHtmlPath),
            hasReportZip: Boolean(job.reportZipPath),
            createdAt: job.createdAt.toISOString(),
            completedAt: job.completedAt?.toISOString() ?? null,
        };
    }
}

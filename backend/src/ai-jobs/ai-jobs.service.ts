import { Injectable, Logger } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { Prisma } from '@prisma/client';
import { randomUUID } from 'crypto';
import * as fs from 'fs';
import * as path from 'path';
import { PrismaService } from '../prisma/prisma.service.ts';

const SYSTEM_BOT_USER_ID = '00000000-0000-0000-0000-000000000001';

type JobType = 'reference' | 'grading';
type JobStatus = 'queued' | 'processing' | 'completed' | 'failed';

interface CreateJobRequest {
    jobType: JobType;
    inputMode: 'monocular' | 'multiview';
    subjectId: string;
    referencePoseUrl?: string;
    videos: { leftUrl: string | null; rightUrl: string | null };
    metadata: Record<string, string>;
    options: { targetFps: number; generateReport: boolean };
}

interface JobArtifacts {
    pose3dUrl: string;
    reportHtmlUrl: string | null;
    reportZipUrl: string | null;
}

interface JobResponse {
    jobId: string;
    jobType: JobType;
    status: JobStatus;
    stage: string;
    progress: number;
    score: number | null;
    summaryComment: string | null;
    mistakes: unknown[];
    timeline: unknown[];
    artifacts: JobArtifacts | null;
    error: { code: string; message: string; stage: string; retryable?: boolean } | null;
    createdAt: string;
    startedAt: string | null;
    completedAt: string | null;
}

interface StoredArtifactPaths {
    pose3dPath: string;
    reportHtmlPath: string | null;
    reportZipPath: string | null;
}

@Injectable()
export class AiJobsService {
    private readonly logger = new Logger(AiJobsService.name);
    private readonly baseUrl: string;
    private readonly apiKey: string;
    private readonly backendPublicBaseUrl: string;
    private readonly artifactStorageDir: string;
    private readonly pollIntervalMs: number;
    private readonly timeoutMs: number;

    constructor(
        private readonly prisma: PrismaService,
        private readonly config: ConfigService,
    ) {
        this.baseUrl = (
            this.config.get<string>('AI_SERVICE_BASE_URL') || 'http://127.0.0.1:8000'
        ).replace(/\/$/, '');
        this.apiKey = this.config.get<string>('AI_API_KEY') || '';
        this.backendPublicBaseUrl = (
            this.config.get<string>('BACKEND_PUBLIC_BASE_URL') ||
            this.config.get<string>('SERVER_URL') ||
            'http://127.0.0.1:3000'
        ).replace(/\/$/, '');
        this.artifactStorageDir = path.resolve(
            process.cwd(),
            this.config.get<string>('AI_ARTIFACT_STORAGE_DIR') || './storage/ai-artifacts',
        );
        this.pollIntervalMs = this.readPositiveInteger('AI_POLL_INTERVAL_MS', 1000);
        this.timeoutMs = this.readPositiveInteger('AI_JOB_TIMEOUT_MS', 300000);
        fs.mkdirSync(this.artifactStorageDir, { recursive: true });
    }

    private readPositiveInteger(key: string, fallback: number): number {
        const value = Number(this.config.get<string>(key));
        return Number.isSafeInteger(value) && value >= 0 ? value : fallback;
    }

    private headers(idempotencyKey?: string): Record<string, string> {
        return {
            accept: 'application/json',
            ...(this.apiKey ? { 'X-API-Key': this.apiKey } : {}),
            ...(idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : {}),
        };
    }

    private async parseError(response: Response): Promise<string> {
        const text = await response.text();
        try {
            const parsed = JSON.parse(text) as { error?: { message?: string }; message?: string };
            return parsed.error?.message || parsed.message || text || response.statusText;
        } catch {
            return text || response.statusText;
        }
    }

    private async sleep(): Promise<void> {
        if (this.pollIntervalMs === 0) {
            return;
        }
        await new Promise((resolve) => setTimeout(resolve, this.pollIntervalMs));
    }

    private parseDate(value: string | null): Date | null {
        if (!value) {
            return null;
        }
        const parsed = new Date(value);
        return Number.isNaN(parsed.getTime()) ? null : parsed;
    }

    private artifactUrl(url: string): string {
        return new URL(url, `${this.baseUrl}/`).toString();
    }

    private async downloadArtifact(url: string, destination: string): Promise<void> {
        const response = await fetch(this.artifactUrl(url), { headers: this.headers() });
        if (!response.ok) {
            throw new Error(`Artifact download failed: ${await this.parseError(response)}`);
        }
        const content = new Uint8Array(await response.arrayBuffer());
        await fs.promises.writeFile(destination, content);
    }

    private async storeArtifacts(
        internalJobId: string,
        artifacts: JobArtifacts,
    ): Promise<StoredArtifactPaths> {
        const directory = path.join(this.artifactStorageDir, internalJobId);
        await fs.promises.mkdir(directory, { recursive: true });
        const paths: StoredArtifactPaths = {
            pose3dPath: path.join(directory, 'pose3d.json'),
            reportHtmlPath: artifacts.reportHtmlUrl ? path.join(directory, 'report.html') : null,
            reportZipPath: artifacts.reportZipUrl ? path.join(directory, 'report.zip') : null,
        };
        await this.downloadArtifact(artifacts.pose3dUrl, paths.pose3dPath);
        if (artifacts.reportHtmlUrl && paths.reportHtmlPath) {
            await this.downloadArtifact(artifacts.reportHtmlUrl, paths.reportHtmlPath);
        }
        if (artifacts.reportZipUrl && paths.reportZipPath) {
            await this.downloadArtifact(artifacts.reportZipUrl, paths.reportZipPath);
        }
        return paths;
    }

    private async submitAndWait(
        postId: string,
        referencePostId: string | null,
        request: CreateJobRequest,
        explicitRetry: boolean,
    ): Promise<{ internalJobId: string; response: JobResponse; paths: StoredArtifactPaths }> {
        const idempotencyKey = explicitRetry
            ? `${request.jobType}:${postId}:retry:${randomUUID()}`
            : `${request.jobType}:${postId}:v1`;
        const stored = await this.prisma.aiJob.upsert({
            where: { idempotencyKey },
            update: {},
            create: {
                postId,
                referencePostId,
                idempotencyKey,
                jobType: request.jobType,
                requestPayload: request as unknown as Prisma.InputJsonValue,
            },
        });

        try {
            const createResponse = await fetch(`${this.baseUrl}/v1/jobs`, {
                method: 'POST',
                headers: {
                    ...this.headers(idempotencyKey),
                    'Content-Type': 'application/json',
                },
                body: JSON.stringify(request),
            });
            if (!createResponse.ok) {
                throw new Error(
                    `AI job submission failed: ${await this.parseError(createResponse)}`,
                );
            }
            const created = (await createResponse.json()) as {
                jobId: string;
                status: JobStatus;
            };
            await this.prisma.aiJob.update({
                where: { id: stored.id },
                data: { externalJobId: created.jobId, status: created.status },
            });

            const deadline = Date.now() + this.timeoutMs;
            while (Date.now() <= deadline) {
                const statusResponse = await fetch(`${this.baseUrl}/v1/jobs/${created.jobId}`, {
                    headers: this.headers(),
                });
                if (!statusResponse.ok) {
                    throw new Error(
                        `AI job polling failed: ${await this.parseError(statusResponse)}`,
                    );
                }
                const result = (await statusResponse.json()) as JobResponse;
                const isFinalizingArtifacts = result.status === 'completed';
                await this.prisma.aiJob.update({
                    where: { id: stored.id },
                    data: {
                        // Do not expose "completed" until every artifact is durably stored.
                        // Otherwise clients can stop polling before report paths are available.
                        status: isFinalizingArtifacts ? 'processing' : result.status,
                        stage: isFinalizingArtifacts ? 'reporting' : result.stage,
                        progress: isFinalizingArtifacts ? 99 : result.progress,
                        resultPayload: result as unknown as Prisma.InputJsonValue,
                        errorPayload: result.error
                            ? (result.error as unknown as Prisma.InputJsonValue)
                            : undefined,
                        startedAt: this.parseDate(result.startedAt),
                        completedAt: this.parseDate(result.completedAt),
                    },
                });
                if (result.status === 'failed') {
                    throw new Error(result.error?.message || 'AI job failed');
                }
                if (result.status === 'completed') {
                    if (!result.artifacts) {
                        throw new Error('Completed AI job did not return artifacts');
                    }
                    const paths = await this.storeArtifacts(stored.id, result.artifacts);
                    await this.prisma.aiJob.update({
                        where: { id: stored.id },
                        data: {
                            ...paths,
                            status: 'completed',
                            stage: 'completed',
                            progress: 100,
                        },
                    });
                    return { internalJobId: stored.id, response: result, paths };
                }
                await this.sleep();
            }
            throw new Error(`AI job ${created.jobId} timed out`);
        } catch (error) {
            const message = error instanceof Error ? error.message : String(error);
            await this.prisma.aiJob.update({
                where: { id: stored.id },
                data: {
                    status: 'failed',
                    stage: 'failed',
                    errorPayload: {
                        code: 'BACKEND_AI_ERROR',
                        message,
                        stage: 'backend',
                    },
                    completedAt: new Date(),
                },
            });
            throw error;
        }
    }

    private inputMode(leftUrl: string | null, rightUrl: string | null): 'monocular' | 'multiview' {
        return leftUrl && rightUrl ? 'multiview' : 'monocular';
    }

    async processReference(postId: string, explicitRetry = false): Promise<void> {
        const post = await this.prisma.post.findUnique({
            where: { id: postId },
            include: { owner: true },
        });
        if (!post || (!post.leftVideo && !post.rightVideo)) {
            throw new Error(`Reference post ${postId} has no usable video`);
        }
        const request: CreateJobRequest = {
            jobType: 'reference',
            inputMode: this.inputMode(post.leftVideo, post.rightVideo),
            subjectId: post.id,
            videos: { leftUrl: post.leftVideo, rightUrl: post.rightVideo },
            metadata: {
                postId: post.id,
                courseId: post.courseId || post.ownerId,
                exerciseId: post.id,
                exerciseTitle: post.content || 'Dance exercise',
                authorName: post.owner.username || post.owner.phonenumber,
            },
            options: { targetFps: 15, generateReport: true },
        };
        const completed = await this.submitAndWait(post.id, null, request, explicitRetry);
        await this.prisma.referenceArtifact.upsert({
            where: { postId: post.id },
            update: {
                aiJobId: completed.internalJobId,
                sourceJobId: completed.response.jobId,
                ...completed.paths,
            },
            create: {
                postId: post.id,
                aiJobId: completed.internalJobId,
                sourceJobId: completed.response.jobId,
                ...completed.paths,
            },
        });
        this.logger.log(`Reference pose ready for post ${post.id}`);
    }

    async processGrading(postId: string, explicitRetry = false): Promise<void> {
        const post = await this.prisma.post.findUnique({
            where: { id: postId },
            include: { owner: true },
        });
        if (!post?.exerciseId || (!post.leftVideo && !post.rightVideo)) {
            throw new Error(`Submission ${postId} is missing its exercise or video`);
        }
        let reference = await this.prisma.referenceArtifact.findUnique({
            where: { postId: post.exerciseId },
        });
        if (!reference) {
            await this.processReference(post.exerciseId);
            reference = await this.prisma.referenceArtifact.findUnique({
                where: { postId: post.exerciseId },
            });
        }
        if (!reference) {
            throw new Error(`Reference pose for exercise ${post.exerciseId} is unavailable`);
        }
        const request: CreateJobRequest = {
            jobType: 'grading',
            inputMode: this.inputMode(post.leftVideo, post.rightVideo),
            subjectId: post.id,
            referencePoseUrl: `${this.backendPublicBaseUrl}/it4788/ai-artifacts/${post.exerciseId}/pose3d.json`,
            videos: { leftUrl: post.leftVideo, rightUrl: post.rightVideo },
            metadata: {
                postId: post.id,
                courseId: post.courseId || '',
                exerciseId: post.exerciseId,
                exerciseTitle: post.content || 'Dance submission',
                authorName: post.owner.username || post.owner.phonenumber,
            },
            options: { targetFps: 15, generateReport: true },
        };
        const completed = await this.submitAndWait(
            post.id,
            post.exerciseId,
            request,
            explicitRetry,
        );
        const result = completed.response;
        await this.prisma.comment.deleteMany({
            where: { postId: post.id, authorId: SYSTEM_BOT_USER_ID },
        });
        await this.prisma.comment.create({
            data: {
                postId: post.id,
                authorId: SYSTEM_BOT_USER_ID,
                content: result.summaryComment,
                score: result.score?.toString() ?? null,
                detailMistakes: JSON.stringify({
                    version: '1.0',
                    summaryComment: result.summaryComment,
                    mistakes: result.mistakes,
                    timeline: result.timeline,
                    artifacts: {
                        pose3dPath: completed.paths.pose3dPath,
                        reportHtmlPath: completed.paths.reportHtmlPath,
                        reportZipPath: completed.paths.reportZipPath,
                    },
                }),
            },
        });
        this.logger.log(`Grading completed for submission ${post.id}`);
    }
}

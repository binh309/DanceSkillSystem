import { ConfigService } from '@nestjs/config';
import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';
import { AiJobsService } from '../../src/ai-jobs/ai-jobs.service.ts';
import { PrismaService } from '../../src/prisma/prisma.service.ts';

const teacherPost = {
    id: '10000000-0000-0000-0000-000000000001',
    ownerId: '10000000-0000-0000-0000-000000000002',
    courseId: null,
    exerciseId: null,
    content: 'Teacher exercise',
    leftVideo: 'http://127.0.0.1:3000/it4788/videos/teacher.mp4/stream',
    rightVideo: null,
    owner: { username: 'Teacher', phonenumber: '0900000001' },
};

const studentPost = {
    id: '20000000-0000-0000-0000-000000000001',
    ownerId: '20000000-0000-0000-0000-000000000002',
    courseId: teacherPost.ownerId,
    exerciseId: teacherPost.id,
    content: 'Student submission',
    leftVideo: 'http://127.0.0.1:3000/it4788/videos/student.mp4/stream',
    rightVideo: null,
    owner: { username: 'Student', phonenumber: '0900000002' },
};

function jsonResponse(body: unknown, status = 200): Response {
    return new Response(JSON.stringify(body), {
        status,
        headers: { 'Content-Type': 'application/json' },
    });
}

describe('AiJobsService', () => {
    let artifactDir: string;
    let originalFetch: typeof global.fetch;
    let mockFetch: jest.Mock;
    let prisma: any;
    let service: AiJobsService;

    beforeEach(async () => {
        artifactDir = await fs.promises.mkdtemp(path.join(os.tmpdir(), 'dance-skill-ai-'));
        originalFetch = global.fetch;
        mockFetch = jest.fn();
        global.fetch = mockFetch;
        prisma = {
            post: { findUnique: jest.fn() },
            aiJob: {
                upsert: jest.fn().mockResolvedValue({ id: 'internal-job-id' }),
                update: jest.fn().mockResolvedValue({}),
            },
            referenceArtifact: {
                findUnique: jest.fn(),
                upsert: jest.fn().mockResolvedValue({}),
            },
            comment: {
                deleteMany: jest.fn().mockResolvedValue({ count: 0 }),
                create: jest.fn().mockResolvedValue({ id: 'comment-id' }),
            },
        };
        const config = new ConfigService({
            AI_SERVICE_BASE_URL: 'http://ai.local:8000',
            AI_API_KEY: 'test-key',
            BACKEND_PUBLIC_BASE_URL: 'http://backend.local:3000',
            AI_ARTIFACT_STORAGE_DIR: artifactDir,
            AI_POLL_INTERVAL_MS: '0',
            AI_JOB_TIMEOUT_MS: '5000',
        });
        service = new AiJobsService(prisma as PrismaService, config);
    });

    afterEach(async () => {
        global.fetch = originalFetch;
        await fs.promises.rm(artifactDir, { recursive: true, force: true });
    });

    it('creates a reference job and stores its durable pose artifact', async () => {
        prisma.post.findUnique.mockResolvedValue(teacherPost);
        mockFetch
            .mockResolvedValueOnce(
                jsonResponse(
                    {
                        jobId: 'job-reference',
                        status: 'queued',
                        statusUrl: '/v1/jobs/job-reference',
                        createdAt: '2026-12-14T00:00:00Z',
                    },
                    202,
                ),
            )
            .mockResolvedValueOnce(
                jsonResponse({
                    jobId: 'job-reference',
                    jobType: 'reference',
                    status: 'completed',
                    stage: 'completed',
                    progress: 100,
                    score: null,
                    summaryComment: null,
                    mistakes: [],
                    timeline: [],
                    artifacts: {
                        pose3dUrl: '/v1/artifacts/job-reference/pose3d.json',
                        reportHtmlUrl: '/v1/artifacts/job-reference/report.html',
                        reportZipUrl: '/v1/artifacts/job-reference/report.zip',
                    },
                    error: null,
                    createdAt: '2026-12-14T00:00:00Z',
                    startedAt: '2026-12-14T00:00:01Z',
                    completedAt: '2026-12-14T00:00:02Z',
                }),
            )
            .mockResolvedValueOnce(jsonResponse({ schemaVersion: '1.0', frames: [] }))
            .mockResolvedValueOnce(new Response('<html>report</html>'))
            .mockResolvedValueOnce(new Response('zip-content'));

        await service.processReference(teacherPost.id);

        const createCall = mockFetch.mock.calls[0];
        expect(createCall[0]).toBe('http://ai.local:8000/v1/jobs');
        const request = JSON.parse(createCall[1].body as string) as Record<string, unknown>;
        expect(request.jobType).toBe('reference');
        expect(request.inputMode).toBe('monocular');
        expect(prisma.referenceArtifact.upsert).toHaveBeenCalled();
        const saved = prisma.referenceArtifact.upsert.mock.calls[0][0].create;
        expect(fs.existsSync(saved.pose3dPath)).toBe(true);
        expect(fs.existsSync(saved.reportZipPath)).toBe(true);
        const jobUpdates = prisma.aiJob.update.mock.calls.map(
            (call: [{ data: Record<string, unknown> }]) => call[0].data,
        );
        expect(jobUpdates).toEqual(
            expect.arrayContaining([
                expect.objectContaining({ status: 'processing', stage: 'reporting', progress: 99 }),
                expect.objectContaining({
                    status: 'completed',
                    stage: 'completed',
                    progress: 100,
                    reportHtmlPath: expect.any(String),
                    reportZipPath: expect.any(String),
                }),
            ]),
        );
    });

    it('grades a submission and stores structured feedback in detailMistakes', async () => {
        prisma.post.findUnique.mockResolvedValue(studentPost);
        prisma.referenceArtifact.findUnique.mockResolvedValue({
            postId: teacherPost.id,
            pose3dPath: path.join(artifactDir, 'reference-pose3d.json'),
        });
        mockFetch
            .mockResolvedValueOnce(
                jsonResponse(
                    {
                        jobId: 'job-grading',
                        status: 'queued',
                        statusUrl: '/v1/jobs/job-grading',
                        createdAt: '2026-12-14T00:00:00Z',
                    },
                    202,
                ),
            )
            .mockResolvedValueOnce(
                jsonResponse({
                    jobId: 'job-grading',
                    jobType: 'grading',
                    status: 'completed',
                    stage: 'completed',
                    progress: 100,
                    score: 82.4,
                    summaryComment: 'Good attempt',
                    mistakes: [{ code: 'JOINT_ANGLE_DEVIATION', joint: 'left_elbow' }],
                    timeline: [{ timeMs: 0, score: 82.4, worstJoint: 'left_elbow' }],
                    artifacts: {
                        pose3dUrl: '/v1/artifacts/job-grading/pose3d.json',
                        reportHtmlUrl: '/v1/artifacts/job-grading/report.html',
                        reportZipUrl: '/v1/artifacts/job-grading/report.zip',
                    },
                    error: null,
                    createdAt: '2026-12-14T00:00:00Z',
                    startedAt: '2026-12-14T00:00:01Z',
                    completedAt: '2026-12-14T00:00:02Z',
                }),
            )
            .mockResolvedValueOnce(jsonResponse({ schemaVersion: '1.0', frames: [] }))
            .mockResolvedValueOnce(new Response('<html>report</html>'))
            .mockResolvedValueOnce(new Response('zip-content'));

        await service.processGrading(studentPost.id);

        const request = JSON.parse(mockFetch.mock.calls[0][1].body as string) as {
            jobType: string;
            referencePoseUrl: string;
        };
        expect(request.jobType).toBe('grading');
        expect(request.referencePoseUrl).toBe(
            `http://backend.local:3000/it4788/ai-artifacts/${teacherPost.id}/pose3d.json`,
        );
        const commentData = prisma.comment.create.mock.calls[0][0].data;
        expect(commentData.score).toBe('82.4');
        expect(JSON.parse(commentData.detailMistakes).mistakes).toHaveLength(1);
    });
});

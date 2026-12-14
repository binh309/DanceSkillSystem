import { ConfigModule } from '@nestjs/config';
import { Test, TestingModule } from '@nestjs/testing';
import { UserRole } from '@prisma/client';
import { AiJobsModule } from '../../src/ai-jobs/ai-jobs.module.ts';
import { AiJobsService } from '../../src/ai-jobs/ai-jobs.service.ts';
import { PrismaService } from '../../src/prisma/prisma.service.ts';

const describeIntegration =
    process.env.RUN_MOCK_AI_INTEGRATION === 'true' ? describe : describe.skip;

describeIntegration('Mock AI integration', () => {
    let module: TestingModule;
    let prisma: PrismaService;
    let aiJobs: AiJobsService;
    let teacherPostId: string;
    let studentPostId: string;

    beforeAll(async () => {
        process.env.AI_SERVICE_BASE_URL = 'http://127.0.0.1:8000';
        process.env.AI_POLL_INTERVAL_MS = '50';
        process.env.AI_JOB_TIMEOUT_MS = '15000';
        module = await Test.createTestingModule({
            imports: [ConfigModule.forRoot({ isGlobal: true, envFilePath: '.env' }), AiJobsModule],
        }).compile();
        prisma = module.get(PrismaService);
        aiJobs = module.get(AiJobsService);
        await prisma.$connect();
    });

    afterAll(async () => {
        if (studentPostId) {
            await prisma.post.deleteMany({ where: { id: studentPostId } });
        }
        if (teacherPostId) {
            await prisma.post.deleteMany({ where: { id: teacherPostId } });
        }
        await module?.close();
    });

    it('runs reference then grading and persists the result', async () => {
        const teacher = await prisma.user.findUnique({ where: { phonenumber: '0900000001' } });
        const student = await prisma.user.findUnique({ where: { phonenumber: '0900000002' } });
        expect(teacher?.role).toBe(UserRole.GV);
        expect(student?.role).toBe(UserRole.HV);

        const teacherPost = await prisma.post.create({
            data: {
                ownerId: teacher!.id,
                content: 'Mock AI integration exercise',
                media: ['http://127.0.0.1:3000/it4788/videos/integration-teacher.mp4/stream'],
                leftVideo:
                    'http://127.0.0.1:3000/it4788/videos/integration-teacher.mp4/stream',
            },
        });
        teacherPostId = teacherPost.id;
        await aiJobs.processReference(teacherPost.id, true);

        const reference = await prisma.referenceArtifact.findUnique({
            where: { postId: teacherPost.id },
        });
        expect(reference?.pose3dPath).toBeTruthy();

        const studentPost = await prisma.post.create({
            data: {
                ownerId: student!.id,
                content: 'Mock AI integration submission',
                media: ['http://127.0.0.1:3000/it4788/videos/integration-student.mp4/stream'],
                leftVideo:
                    'http://127.0.0.1:3000/it4788/videos/integration-student.mp4/stream',
                courseId: teacher!.id,
                exerciseId: teacherPost.id,
            },
        });
        studentPostId = studentPost.id;
        await aiJobs.processGrading(studentPost.id, true);

        const comment = await prisma.comment.findFirst({
            where: {
                postId: studentPost.id,
                authorId: '00000000-0000-0000-0000-000000000001',
            },
        });
        expect(Number(comment?.score)).toBeGreaterThanOrEqual(0);
        const details = JSON.parse(comment!.detailMistakes!) as {
            mistakes: unknown[];
            timeline: unknown[];
        };
        expect(Array.isArray(details.mistakes)).toBe(true);
        expect(Array.isArray(details.timeline)).toBe(true);
    }, 30000);
});

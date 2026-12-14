import { Test, TestingModule } from '@nestjs/testing';
import { MediaService } from '../../src/posts/media.service';
import { ConfigService } from '@nestjs/config';
import { v2 as cloudinary } from 'cloudinary';
import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';

jest.mock('cloudinary', () => ({
    v2: {
        config: jest.fn(),
        uploader: {
            upload_stream: jest.fn(),
        },
    },
}));

describe('MediaService', () => {
    let service: MediaService;

    const mockConfig = {
        MEDIA_BASE_URL: 'http://localhost:8000',
        MEDIA_API_KEY: 'mock_key',
        MEDIA_API_SUBJECT: 'mock_subject',
        SERVER_URL: 'http://localhost:3000',
        CLOUDINARY_CLOUD_NAME: 'mock_cloud',
        CLOUDINARY_API_KEY: 'mock_c_key',
        CLOUDINARY_API_SECRET: 'mock_c_secret',
        USE_CLOUDINARY: 'true',
        MEDIA_STORAGE_MODE: 'cloudinary',
    };

    beforeEach(async () => {
        const module: TestingModule = await Test.createTestingModule({
            providers: [
                MediaService,
                {
                    provide: ConfigService,
                    useValue: {
                        get: jest.fn((key: string) => mockConfig[key as keyof typeof mockConfig]),
                    },
                },
            ],
        }).compile();

        service = module.get<MediaService>(MediaService);
        (service as any).useCloudinary = true;
    });

    afterEach(() => {
        jest.clearAllMocks();
    });

    it('should be defined', () => {
        expect(service).toBeDefined();
    });

    describe('getProxiedUrl', () => {
        it('should bypass Cloudinary URLs', () => {
            const cloudinaryUrl =
                'https://res.cloudinary.com/dxqd8pxuj/video/upload/v12345/sample.mp4';
            expect(service.getProxiedUrl(cloudinaryUrl)).toBe(cloudinaryUrl);
        });

        it('should proxy RunPod server URLs', () => {
            const directUrl = 'http://localhost:8000/v1/videos/vid_123/download';
            expect(service.getProxiedUrl(directUrl)).toBe(
                'http://localhost:3000/it4788/videos/vid_123/stream',
            );
        });

        it('should return already proxied URLs as-is (with stream)', () => {
            const proxiedUrl = 'http://localhost:3000/it4788/videos/vid_123/stream';
            expect(service.getProxiedUrl(proxiedUrl)).toBe(proxiedUrl);
        });

        it('should convert download proxy URL to stream proxy URL', () => {
            const downloadProxiedUrl = 'http://localhost:3000/it4788/videos/vid_123/download';
            expect(service.getProxiedUrl(downloadProxiedUrl)).toBe(
                'http://localhost:3000/it4788/videos/vid_123/stream',
            );
        });
    });

    describe.skip('uploadFile - Cloudinary', () => {
        it('should upload video to Cloudinary when configured', async () => {
            const mockSecureUrl = 'https://res.cloudinary.com/dxqd8pxuj/video/upload/sample.mp4';
            const mockUploadStream = jest.fn(
                (options: any, callback: (error: any, result: any) => void) => {
                    setTimeout(() => {
                        callback(null, { secure_url: mockSecureUrl });
                    }, 0);
                    return {
                        end: jest.fn(),
                    };
                },
            );

            (cloudinary.uploader.upload_stream as jest.Mock).mockImplementation(mockUploadStream);

            const mockFile = {
                buffer: Buffer.from('fake-video-content'),
                mimetype: 'video/mp4',
                originalname: 'video.mp4',
            } as Express.Multer.File;

            const url = await service.uploadFile(mockFile);
            expect(url).toBe(mockSecureUrl);
            expect(cloudinary.uploader.upload_stream).toHaveBeenCalledWith(
                expect.objectContaining({
                    resource_type: 'video',
                    folder: 'mercari_media',
                }),
                expect.any(Function),
            );
        });

        it('should upload image to Cloudinary when configured', async () => {
            const mockSecureUrl = 'https://res.cloudinary.com/dxqd8pxuj/image/upload/sample.jpg';
            const mockUploadStream = jest.fn(
                (options: any, callback: (error: any, result: any) => void) => {
                    setTimeout(() => {
                        callback(null, { secure_url: mockSecureUrl });
                    }, 0);
                    return {
                        end: jest.fn(),
                    };
                },
            );

            (cloudinary.uploader.upload_stream as jest.Mock).mockImplementation(mockUploadStream);

            const mockFile = {
                buffer: Buffer.from('fake-image-content'),
                mimetype: 'image/jpeg',
                originalname: 'image.jpg',
            } as Express.Multer.File;

            const url = await service.uploadFile(mockFile);
            expect(url).toBe(mockSecureUrl);
            expect(cloudinary.uploader.upload_stream).toHaveBeenCalledWith(
                expect.objectContaining({
                    resource_type: 'image',
                    folder: 'mercari_media',
                }),
                expect.any(Function),
            );
        });
    });

    describe('local storage', () => {
        let tempDir: string;
        let localService: MediaService;

        beforeEach(async () => {
            tempDir = await fs.promises.mkdtemp(path.join(os.tmpdir(), 'dance-skill-media-'));
            const localConfig = new ConfigService({
                MEDIA_STORAGE_MODE: 'local',
                MEDIA_STORAGE_DIR: tempDir,
                SERVER_URL: 'http://127.0.0.1:3000',
                USE_CLOUDINARY: 'false',
            });
            localService = new MediaService(localConfig);
        });

        afterEach(async () => {
            await fs.promises.rm(tempDir, { recursive: true, force: true });
        });

        it('stores and streams a complete video', async () => {
            const content = Buffer.from('local-video-content');
            const url = await localService.uploadFile({
                buffer: content,
                mimetype: 'video/mp4',
                originalname: 'teacher.mp4',
            } as Express.Multer.File);
            const fileName = new URL(url).pathname.split('/').at(-2);

            expect(fileName).toMatch(/^[0-9a-f-]+\.mp4$/);
            const response = await localService.getVideoResponse(fileName!);
            expect(response.status).toBe(200);
            expect(response.headers.get('content-type')).toBe('video/mp4');
            expect(Buffer.from(await response.arrayBuffer())).toEqual(content);
        });

        it('supports HTTP byte ranges', async () => {
            const url = await localService.uploadFile({
                buffer: Buffer.from('0123456789'),
                mimetype: 'video/webm',
                originalname: 'student.webm',
            } as Express.Multer.File);
            const fileName = new URL(url).pathname.split('/').at(-2);

            const response = await localService.getVideoResponse(fileName!, 'bytes=2-5');
            expect(response.status).toBe(206);
            expect(response.headers.get('content-range')).toBe('bytes 2-5/10');
            expect(Buffer.from(await response.arrayBuffer()).toString()).toBe('2345');
        });

        it('rejects path traversal identifiers', async () => {
            await expect(localService.getVideoResponse('../secret.mp4')).rejects.toThrow(
                'Invalid local media identifier',
            );
        });
    });
});

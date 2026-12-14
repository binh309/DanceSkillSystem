import type { AiJobStatus, PostItem, Session } from './types';

const API_BASE = (import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:3000/it4788').replace(/\/$/, '');
const DEVICE_TOKEN_KEY = 'dance-skill-device-token';

function browserDeviceToken(): string {
  const existing = localStorage.getItem(DEVICE_TOKEN_KEY);
  if (existing) return existing;
  const token = `web-${crypto.randomUUID()}`;
  localStorage.setItem(DEVICE_TOKEN_KEY, token);
  return token;
}

interface LegacyEnvelope<T> {
  code: string;
  message: string;
  data?: T;
}

export class ApiError extends Error {
  constructor(message: string, public readonly status: number, public readonly code?: string) {
    super(message);
  }
}

async function legacyRequest<T>(path: string, init: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, init);
  const body = (await response.json()) as LegacyEnvelope<T>;
  if (!response.ok || body.code !== '1000') {
    throw new ApiError(body.message || 'Request failed', response.status, body.code);
  }
  return body.data as T;
}

export async function login(phonenumber: string, password: string): Promise<Session> {
  return legacyRequest<Session>('/login', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ phonenumber, password, devtoken: browserDeviceToken() }),
  });
}

export async function listPosts(token: string): Promise<PostItem[]> {
  try {
    const data = await legacyRequest<{ posts: PostItem[] }>('/get_list_posts', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ token, index: '0', count: '50' }),
    });
    return data.posts;
  } catch (error) {
    if (error instanceof ApiError && error.code === '9994') return [];
    throw error;
  }
}

export interface CreatePostInput {
  token: string;
  described: string;
  left?: File | null;
  right?: File | null;
  courseId?: string;
  exerciseId?: string;
}

export async function createPost(input: CreatePostInput): Promise<{ id: string }> {
  const form = new FormData();
  form.set('token', input.token);
  form.set('described', input.described);
  form.set('device_master', 'web');
  if (input.courseId) form.set('course_id', input.courseId);
  if (input.exerciseId) form.set('exercise_id', input.exerciseId);
  if (input.left) form.set('left_video', input.left);
  if (input.right) form.set('right_video', input.right);
  return legacyRequest<{ id: string }>('/add_post', { method: 'POST', body: form });
}

export async function latestAiJob(token: string, postId: string): Promise<AiJobStatus | null> {
  const response = await fetch(`${API_BASE}/ai-jobs/posts/${postId}/latest`, {
    headers: { 'X-User-Token': token },
  });
  if (response.status === 404) return null;
  if (!response.ok) throw new ApiError('Could not load AI status', response.status);
  return (await response.json()) as AiJobStatus;
}

export async function retryGrading(token: string, postId: string): Promise<void> {
  await legacyRequest('/regrade_post', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ token, id: postId }),
  });
}

export async function fetchReport(token: string, jobId: string, kind: 'html' | 'zip'): Promise<Blob> {
  const fileName = kind === 'html' ? 'report.html' : 'report.zip';
  const response = await fetch(`${API_BASE}/ai-artifacts/jobs/${jobId}/${fileName}`, {
    headers: { 'X-User-Token': token },
  });
  if (!response.ok) throw new ApiError('Report is not available', response.status);
  return response.blob();
}

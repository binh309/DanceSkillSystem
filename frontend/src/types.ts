export type Role = 'GV' | 'HV';

export interface Session {
  id: string;
  username: string;
  token: string;
  role: Role;
}

export interface VideoItem {
  url: string;
  thumb: string;
}

export interface PostItem {
  post_id: string;
  described: string;
  video: VideoItem[];
  created: string;
  comment: string;
  author: {
    id: string;
    username: string;
    avatar: string;
    role: Role;
  };
  exercise_id: string;
}

export interface Mistake {
  code: string;
  joint: string;
  startMs?: number;
  endMs?: number;
  severity?: 'low' | 'medium' | 'high';
  deviation?: number;
  unit?: string;
  message?: string;
}

export interface TimelinePoint {
  timeMs: number;
  score: number;
  worstJoint: string | null;
}

export interface AiJobStatus {
  id: string;
  externalJobId: string | null;
  jobType: 'reference' | 'grading';
  status: 'queued' | 'processing' | 'completed' | 'failed';
  stage: string;
  progress: number;
  score: number | null;
  summaryComment: string | null;
  mistakes: Mistake[];
  timeline: TimelinePoint[];
  error: { message?: string; code?: string } | null;
  hasReportHtml: boolean;
  hasReportZip: boolean;
}

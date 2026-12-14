import { FormEvent, useCallback, useEffect, useMemo, useState } from 'react';
import {
  ApiError,
  createPost,
  fetchReport,
  latestAiJob,
  listPosts,
  login,
  retryGrading,
} from './api';
import type { AiJobStatus, PostItem, Role, Session } from './types';

const SESSION_KEY = 'dance-skill-session';

function loadSession(): Session | null {
  try {
    const value = localStorage.getItem(SESSION_KEY);
    return value ? (JSON.parse(value) as Session) : null;
  } catch {
    return null;
  }
}

function humanError(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof Error) return error.message;
  return 'Something went wrong. Please try again.';
}

function LoginScreen({ onLogin }: { onLogin: (session: Session) => void }) {
  const [role, setRole] = useState<Role>('GV');
  const [phone, setPhone] = useState('0900000001');
  const [password, setPassword] = useState('Dance123');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  function chooseRole(nextRole: Role) {
    setRole(nextRole);
    setPhone(nextRole === 'GV' ? '0900000001' : '0900000002');
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setLoading(true);
    setError('');
    try {
      const session = await login(phone, password);
      localStorage.setItem(SESSION_KEY, JSON.stringify(session));
      onLogin(session);
    } catch (cause) {
      setError(humanError(cause));
    } finally {
      setLoading(false);
    }
  }

  return (
    <main className="login-shell">
      <section className="login-story">
        <div className="brand-mark">DS</div>
        <p className="eyebrow">IT4409 · AI-assisted practice</p>
        <h1>See the movement.<br />Understand the difference.</h1>
        <p className="lead">
          Upload a teacher reference, compare a student performance, and turn pose data into
          feedback that is easy to act on.
        </p>
        <div className="feature-row">
          <span>3D pose</span><span>DTW alignment</span><span>Offline report</span>
        </div>
      </section>
      <section className="login-panel">
        <form className="login-card" onSubmit={submit}>
          <p className="eyebrow">Welcome back</p>
          <h2>Sign in to your studio</h2>
          <div className="role-switch" aria-label="Demo account role">
            <button type="button" className={role === 'GV' ? 'active' : ''} onClick={() => chooseRole('GV')}>
              Teacher
            </button>
            <button type="button" className={role === 'HV' ? 'active' : ''} onClick={() => chooseRole('HV')}>
              Student
            </button>
          </div>
          <label>
            Phone number
            <input value={phone} onChange={(event) => setPhone(event.target.value)} autoComplete="username" />
          </label>
          <label>
            Password
            <input type="password" value={password} onChange={(event) => setPassword(event.target.value)} autoComplete="current-password" />
          </label>
          {error && <div className="alert error">{error}</div>}
          <button className="primary wide" disabled={loading}>
            {loading ? 'Signing in…' : `Continue as ${role === 'GV' ? 'teacher' : 'student'}`}
          </button>
          <p className="helper">Demo credentials are filled automatically for the selected role.</p>
        </form>
      </section>
    </main>
  );
}

function VideoFields({
  left,
  right,
  onLeft,
  onRight,
}: {
  left: File | null;
  right: File | null;
  onLeft: (file: File | null) => void;
  onRight: (file: File | null) => void;
}) {
  return (
    <div className="video-grid">
      <label className="file-drop">
        <span className="camera-icon">L</span>
        <strong>Left view</strong>
        <small>{left?.name || 'MP4, MOV or WebM · max 100 MB'}</small>
        <input type="file" accept="video/mp4,video/quicktime,video/webm" onChange={(event) => onLeft(event.target.files?.[0] || null)} />
      </label>
      <label className="file-drop">
        <span className="camera-icon">R</span>
        <strong>Right view</strong>
        <small>{right?.name || 'MP4, MOV or WebM · max 100 MB'}</small>
        <input type="file" accept="video/mp4,video/quicktime,video/webm" onChange={(event) => onRight(event.target.files?.[0] || null)} />
      </label>
    </div>
  );
}

function PostCard({ post, selected, onSelect }: { post: PostItem; selected?: boolean; onSelect?: () => void }) {
  return (
    <article className={`post-card ${selected ? 'selected' : ''}`} onClick={onSelect}>
      <div className="post-media">
        {post.video[0] ? <video src={post.video[0].url} controls preload="metadata" /> : <div className="video-placeholder">No preview</div>}
        <span className="view-count">{post.video.length} view{post.video.length === 1 ? '' : 's'}</span>
      </div>
      <div className="post-copy">
        <p className="eyebrow">{post.author.role === 'GV' ? 'Teacher reference' : 'Student submission'}</p>
        <h3>{post.described || 'Untitled movement'}</h3>
        <p>{post.author.username || 'Dance Skill user'}</p>
      </div>
    </article>
  );
}

const STAGE_LABELS: Record<string, string> = {
  queued: 'Waiting in queue',
  downloading: 'Reading videos',
  validating: 'Validating input',
  pose2d: 'Detecting body keypoints',
  pose3d: 'Lifting pose to 3D',
  alignment: 'Aligning movement timing',
  scoring: 'Calculating the score',
  reporting: 'Building your report',
  completed: 'Analysis complete',
  failed: 'Analysis failed',
};

function JobProgress({ job }: { job: AiJobStatus | null }) {
  const progress = job?.progress ?? 3;
  return (
    <section className="progress-card">
      <div className="progress-head">
        <div>
          <p className="eyebrow">AI processing</p>
          <h3>{job ? STAGE_LABELS[job.stage] || job.stage : 'Preparing the job'}</h3>
        </div>
        <strong>{progress}%</strong>
      </div>
      <div className="progress-track"><span style={{ width: `${Math.max(progress, 3)}%` }} /></div>
      <p className="helper">You can leave this page; progress is stored safely by the backend.</p>
    </section>
  );
}

function ResultPanel({ session, job, onRetry }: { session: Session; job: AiJobStatus; onRetry: () => void }) {
  const [reportError, setReportError] = useState('');

  async function openReport(kind: 'html' | 'zip') {
    setReportError('');
    try {
      const blob = await fetchReport(session.token, job.id, kind);
      const url = URL.createObjectURL(blob);
      if (kind === 'html') {
        window.open(url, '_blank', 'noopener,noreferrer');
      } else {
        const anchor = document.createElement('a');
        anchor.href = url;
        anchor.download = 'dance-skill-report.zip';
        anchor.click();
      }
      window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
    } catch (cause) {
      setReportError(humanError(cause));
    }
  }

  if (job.status === 'failed') {
    return (
      <section className="result-shell failure">
        <p className="eyebrow">Could not finish analysis</p>
        <h2>{job.error?.message || 'The AI service could not process this video.'}</h2>
        <button className="primary" onClick={onRetry}>Try again with a new job</button>
      </section>
    );
  }

  return (
    <section className="result-shell">
      <div className="score-hero">
        <div className="score-ring"><strong>{job.score?.toFixed(1) ?? '—'}</strong><span>/100</span></div>
        <div>
          <p className="eyebrow">Movement score</p>
          <h2>{job.summaryComment || 'Your analysis is ready.'}</h2>
          <div className="button-row">
            {job.hasReportHtml && <button className="primary" onClick={() => openReport('html')}>Open visual report</button>}
            {job.hasReportZip && <button className="secondary" onClick={() => openReport('zip')}>Download ZIP</button>}
          </div>
          {reportError && <p className="error-text">{reportError}</p>}
        </div>
      </div>
      <div className="result-grid">
        <div className="result-card">
          <p className="eyebrow">Key improvements</p>
          {job.mistakes.length === 0 ? <p>No sustained major deviation was detected.</p> : job.mistakes.map((mistake, index) => (
            <div className="mistake" key={`${mistake.code}-${index}`}>
              <span className={`severity ${mistake.severity || 'low'}`}>{mistake.severity || 'note'}</span>
              <div><strong>{mistake.joint?.replaceAll('_', ' ')}</strong><p>{mistake.message || mistake.code}</p></div>
            </div>
          ))}
        </div>
        <div className="result-card">
          <p className="eyebrow">Timeline</p>
          <div className="timeline-list">
            {job.timeline.slice(0, 10).map((point) => (
              <div className="timeline-row" key={point.timeMs}>
                <span>{(point.timeMs / 1000).toFixed(1)}s</span>
                <div><i style={{ width: `${point.score}%` }} /></div>
                <strong>{point.score.toFixed(0)}</strong>
              </div>
            ))}
          </div>
        </div>
      </div>
    </section>
  );
}

function Dashboard({ session, onLogout }: { session: Session; onLogout: () => void }) {
  const [posts, setPosts] = useState<PostItem[]>([]);
  const [loadingPosts, setLoadingPosts] = useState(true);
  const [pageError, setPageError] = useState('');
  const [description, setDescription] = useState('');
  const [left, setLeft] = useState<File | null>(null);
  const [right, setRight] = useState<File | null>(null);
  const [selectedExercise, setSelectedExercise] = useState<PostItem | null>(null);
  const [activePostId, setActivePostId] = useState<string | null>(null);
  const [job, setJob] = useState<AiJobStatus | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const refreshPosts = useCallback(async () => {
    setLoadingPosts(true);
    setPageError('');
    try {
      setPosts(await listPosts(session.token));
    } catch (cause) {
      setPageError(humanError(cause));
    } finally {
      setLoadingPosts(false);
    }
  }, [session.token]);

  useEffect(() => { void refreshPosts(); }, [refreshPosts]);

  useEffect(() => {
    if (!activePostId || job?.status === 'completed' || job?.status === 'failed') return;
    let cancelled = false;
    async function poll() {
      try {
        const next = await latestAiJob(session.token, activePostId!);
        if (!cancelled && next) setJob(next);
      } catch (cause) {
        if (!cancelled) setPageError(humanError(cause));
      }
    }
    void poll();
    const timer = window.setInterval(() => void poll(), 1000);
    return () => { cancelled = true; window.clearInterval(timer); };
  }, [activePostId, job?.status, session.token]);

  const exercises = useMemo(() => posts.filter((post) => post.author.role === 'GV' && !post.exercise_id), [posts]);
  const mySubmissions = useMemo(() => posts.filter((post) => post.author.id === session.id && Boolean(post.exercise_id)), [posts, session.id]);

  async function submitPost(event: FormEvent) {
    event.preventDefault();
    if (!left && !right) {
      setPageError('Choose at least one video view.');
      return;
    }
    if (session.role === 'HV' && !selectedExercise) {
      setPageError('Select a teacher exercise first.');
      return;
    }
    setSubmitting(true);
    setPageError('');
    setJob(null);
    try {
      const result = await createPost({
        token: session.token,
        described: description || (session.role === 'GV' ? 'New dance exercise' : 'Student submission'),
        left,
        right,
        courseId: selectedExercise?.author.id,
        exerciseId: selectedExercise?.post_id,
      });
      setActivePostId(result.id);
      setDescription('');
      setLeft(null);
      setRight(null);
      await refreshPosts();
    } catch (cause) {
      setPageError(humanError(cause));
    } finally {
      setSubmitting(false);
    }
  }

  async function retry() {
    if (!activePostId) return;
    setPageError('');
    setJob(null);
    try {
      await retryGrading(session.token, activePostId);
    } catch (cause) {
      setPageError(humanError(cause));
    }
  }

  function inspectSubmission(post: PostItem) {
    setActivePostId(post.post_id);
    setJob(null);
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand"><span>DS</span><div><strong>Dance Skill</strong><small>Movement studio</small></div></div>
        <div className="user-menu"><span className="role-badge">{session.role === 'GV' ? 'Teacher' : 'Student'}</span><strong>{session.username || 'Demo user'}</strong><button onClick={onLogout}>Sign out</button></div>
      </header>
      <main className="dashboard">
        <section className="welcome-row">
          <div><p className="eyebrow">{session.role === 'GV' ? 'Teacher workspace' : 'Student practice'}</p><h1>{session.role === 'GV' ? 'Create a movement reference' : 'Choose, practise, improve.'}</h1></div>
          <div className="system-chip"><i /> Mock AI ready</div>
        </section>

        {pageError && <div className="alert error">{pageError}</div>}
        {activePostId && (!job || job.status === 'queued' || job.status === 'processing') && <JobProgress job={job} />}
        {job && (job.status === 'completed' || job.status === 'failed') && <ResultPanel session={session} job={job} onRetry={retry} />}

        <div className="workspace-grid">
          <section className="panel upload-panel">
            <p className="eyebrow">{session.role === 'GV' ? 'New reference' : 'Your submission'}</p>
            <h2>{session.role === 'GV' ? 'Upload teacher demonstration' : selectedExercise ? `Respond to “${selectedExercise.described || 'Exercise'}”` : 'Select an exercise below'}</h2>
            <form onSubmit={submitPost}>
              <label>Title or note<textarea value={description} onChange={(event) => setDescription(event.target.value)} placeholder={session.role === 'GV' ? 'Example: Basic arm sequence' : 'What did you focus on?'} /></label>
              <VideoFields left={left} right={right} onLeft={setLeft} onRight={setRight} />
              <button className="primary" disabled={submitting || (session.role === 'HV' && !selectedExercise)}>{submitting ? 'Uploading…' : session.role === 'GV' ? 'Create reference' : 'Submit for analysis'}</button>
            </form>
          </section>
          <aside className="panel guide-panel">
            <p className="eyebrow">Recording checklist</p>
            <ol><li>Keep the full body visible.</li><li>Use a stable camera and good light.</li><li>Record between 3 and 120 seconds.</li><li>One view works; two views improve reliability.</li></ol>
          </aside>
        </div>

        <section className="library">
          <div className="section-heading"><div><p className="eyebrow">{session.role === 'GV' ? 'Your library' : 'Exercise library'}</p><h2>{session.role === 'GV' ? 'Published references' : 'Teacher demonstrations'}</h2></div><button className="secondary" onClick={() => void refreshPosts()}>Refresh</button></div>
          {loadingPosts ? <div className="empty-state">Loading the studio…</div> : exercises.length === 0 ? <div className="empty-state">No teacher references yet. Create the first one.</div> : <div className="card-grid">{exercises.map((post) => <PostCard key={post.post_id} post={post} selected={selectedExercise?.post_id === post.post_id} onSelect={session.role === 'HV' ? () => setSelectedExercise(post) : undefined} />)}</div>}
        </section>

        {session.role === 'HV' && mySubmissions.length > 0 && <section className="library"><div className="section-heading"><div><p className="eyebrow">History</p><h2>My submissions</h2></div></div><div className="card-grid">{mySubmissions.map((post) => <PostCard key={post.post_id} post={post} onSelect={() => inspectSubmission(post)} />)}</div></section>}
      </main>
    </div>
  );
}

export default function App() {
  const [session, setSession] = useState<Session | null>(() => loadSession());

  function logout() {
    localStorage.removeItem(SESSION_KEY);
    setSession(null);
  }

  return session ? <Dashboard session={session} onLogout={logout} /> : <LoginScreen onLogin={setSession} />;
}

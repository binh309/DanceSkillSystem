# Dance Skill System — Architecture

## 1. Context and goal

This project targets the **IT4409** track described in the supplied 20261 assignment:

- The user interacts with a web application.
- A local PC processes teacher and student videos, reconstructs pose, grades the
  student's movement, creates an automatic comment, and renders a report.
- The team has one member and a two-week delivery window.
- Daily application development happens on a Windows 11 machine without a GPU.
  Real-AI development and benchmarking use an interactive Google Colab GPU
  runtime. The final demonstration runs the same portable AI service locally
  on a friend's GPU computer; the original Windows 10 RTX 2060 remains an
  optional fallback rather than a required environment.

The first release is successful when this end-to-end path works reliably:

1. A teacher publishes a reference exercise video.
2. The system extracts and stores a normalized 3D reference pose.
3. A student uploads a submission video.
4. The local AI service aligns the two motions, produces a score and mistakes,
   and renders HTML/ZIP artifacts.
5. The backend stores the result as a system comment.
6. The web application displays progress, score, mistakes, and the report.

## 2. Scope

### P0 — required MVP

- Phone-number authentication and the `GV`/`HV` roles.
- Course enrollment sufficient to connect a student to a teacher.
- Teacher reference post with one video.
- Student submission with one video.
- Background reference extraction and grading jobs.
- Pose2D, Pose3D lifting, temporal alignment, score, and automatic comment.
- HTML report and ZIP artifact.
- Loading, progress, validation, and actionable errors.
- Local persistence and a reproducible demo on the GPU PC.

### P1 — implement after P0 is stable

- Accept and edit one or two original videos (`left`/`right`).
- Process both views independently and aggregate their scores.
- Like, text comment, report post, and block.
- Better report visualization and per-joint feedback.

### P2 — stretch goals

- Non-convex two-view 3D fusion.
- WHAM/GVHMR adapter.
- Advanced search, chat, push notification, and a full admin portal.

The API and data model reserve space for P1/P2, but those features must not
delay the P0 demonstration.

## 3. System context

```text
Phone/camera
    | transfer video by file or LAN
    v
Web browser (React/Vite)
    | REST + polling
    v
Application backend (NestJS)
    |                         \
    | Prisma                  | HTTP job API
    v                         v
PostgreSQL + local media   AI service (FastAPI)
storage                    mock on Win11 / real modules tested in Colab
                           / final service on a local GPU computer
                              |
                              v
                    Pose2D -> Pose3D -> DTW/scoring -> HTML/ZIP
```

The browser never talks directly to the AI service. The NestJS backend owns
authorization, business rules, durable state, automatic comments, and artifact
retention. The AI service is a replaceable compute worker.

## 4. Components and ownership

| Directory | Responsibility | Owner |
| --- | --- | --- |
| `frontend/` | React UI, upload, polling, result/report views | Codex |
| `backend/` | Reused Mercari-server, PostgreSQL, media, jobs, comments | Codex |
| `ai-service/` | Mock/real pipelines, pose, DTW, score, artifacts | Antigravity |
| Root docs/config | Contract, decisions, integration, merge | Codex; reviewed by Antigravity |

No production implementation starts until both agents review
`API_CONTRACT.md` and `DECISIONS.md`. Antigravity does not edit `backend/` or
`frontend/`; Codex does not edit `ai-service/` except during an explicitly
agreed integration fix.

## 5. Deployment modes

### 5.1 Daily development on the Windows 11 machine

- Frontend, NestJS backend, PostgreSQL, and AI service run locally.
- `AI_MODE=mock` returns deterministic fixtures and sample artifacts.
- No GPU or remote PC is required for ordinary UI/backend development.

### 5.2 Real-AI development in Google Colab

- Colab is an interactive development, benchmark, and fixture-generation
  environment—not the deployed FastAPI worker.
- The notebook is a thin launcher: clone the repository, install pinned
  dependencies, download checkpoints, select CUDA, and call normal Python
  modules from `ai-service/`.
- FastAPI is exercised internally using `TestClient` or notebook-local calls.
- No `ngrok`, `cloudflared`, public tunnel, Cloudinary coupling, or Colab-only
  path may enter the application architecture.
- Colab GPU type and availability are treated as variable. Spike output records
  the actual device, VRAM, checkpoint, and per-stage latency.

### 5.3 Final local GPU deployment

- Clone the same repository onto the friend's GPU computer.
- Install the pinned real-mode dependencies and checkpoints.
- Run `AI_MODE=real` through FastAPI locally or over a private LAN.
- The backend calls the worker through a configurable URL; media and artifacts
  cross machine boundaries via HTTP, never machine-local paths.
- Prefer Linux or WSL2 for compatibility with research repositories.
- Re-run the same fixture suite and A1 benchmark before accepting the machine.

Run the entire stack on the GPU computer where practical during defense. Keep
mock mode and precomputed real fixtures as offline fallbacks, but demonstrate
real local inference first.

### 5.4 Conditional Windows 10 WSL2 networking fallback

If the original Windows 10 RTX machine is used, WSL2 uses NAT rather than
Windows 11 mirrored networking. The worker must bind `0.0.0.0`; the Windows host
needs a refreshed `netsh interface portproxy` rule and a Private-profile
firewall rule. This is a fallback deployment procedure, not a dependency of
Colab development or the final friend's-GPU plan.

## 6. Core flows

### 6.1 Teacher reference extraction

```text
Teacher uploads reference video
  -> Backend validates and stores original video
  -> Backend creates jobType=reference
  -> AI downloads video and runs pose pipeline
  -> Backend polls until completed
  -> Backend downloads and durably stores pose3d.json + report.zip
  -> Backend marks the exercise reference READY
```

A student cannot submit against a reference that is not `READY`.

### 6.2 Student grading

```text
Student uploads submission
  -> Backend validates enrollment and stores video
  -> Backend creates jobType=grading with referencePoseUrl
  -> AI downloads input and grades it
  -> Backend polls progress
  -> Backend downloads durable artifacts
  -> Backend creates/updates a SystemBot comment
  -> Web displays score, timeline, mistakes, and HTML report
```

Job creation must be idempotent so a network retry does not grade the same post
twice. A failed job can be retried explicitly without deleting the post.

### 6.3 One and two videos

- `monocular`: at least one of `leftUrl` or `rightUrl` is present.
- `multiview`: both are present and verified as the same synchronized movement.
- P0 runs the monocular pipeline.
- P1 may run monocular inference independently for both videos and aggregate.
- P2 may replace aggregation with true two-view fusion without changing the
  public job lifecycle.

The UI may render a side-by-side/combined viewing asset, but the AI service
always receives the original left/right inputs separately.

## 7. Persistence

The reused backend is NestJS 11 with PostgreSQL/Prisma. Existing concepts such
as `User`, `Post`, `Comment`, `Enrollment`, `leftVideo`, `rightVideo`,
`exerciseId`, `score`, and `detailMistakes` are retained.

Additional durable records are expected for:

- AI job ID, type, status, stage, progress, attempts, and error.
- Reference pose artifact associated with the teacher exercise.
- Backend-owned HTML/ZIP/pose artifact URLs.
- Structured result JSON used to render the report.

For the MVP, videos and artifacts use local filesystem storage behind backend
HTTP endpoints. Cloudinary and Elasticsearch are optional and must not be
required to run the core demo.

## 8. AI pipeline boundary

```text
Download/validate video
  -> sample frames
  -> Pose2D adapter
  -> canonical joint mapping
  -> Pose3D adapter
  -> root/scale normalization
  -> DTW alignment
  -> per-joint/per-frame scoring
  -> mistakes + timeline
  -> HTML/ZIP/pose JSON artifacts
```

The provisional real-mode baseline is YOLO-pose plus TCPFormer. It remains
behind adapters because checkpoint compatibility, input conventions, accuracy,
and actual GPU usage must be verified by the Colab A1 spike and then repeated
on the final local GPU. GPU job concurrency is fixed at one.

## 9. Operational requirements

- All service addresses, public URLs, storage roots, API keys, and modes come
  from environment variables.
- Core AI modules contain no Colab-only paths or notebook dependencies and use
  automatic `cuda`/`cpu` device selection.
- Python, PyTorch, model dependencies, and checkpoint/config identifiers are
  pinned or recorded so Colab results can be reproduced on the local GPU.
- The backend validates data before checking network availability.
- The frontend shows progress for long operations and distinguishes validation,
  connectivity, processing, and model errors.
- Logs include `jobId`, `postId`, and stage, but never tokens or passwords.
- A job timeout/failure does not crash either service.
- The backend treats AI output as untrusted input and validates it against the
  agreed schema before storing or rendering it.

## 10. Definition of the architectural MVP

The architecture is proven only when a fresh local setup can run one teacher
reference and one student submission from upload through persisted automatic
comment and viewable report. A standalone AI notebook is not sufficient.

# Dance Skill System — Two-Week Task Board

Legend: `TODO`, `IN_PROGRESS`, `BLOCKED`, `REVIEW`, `DONE`.

## 1. Working agreement

- Codex owns application architecture, `backend/`, `frontend/`, integration,
  tests, docs, and merge.
- Antigravity owns `ai-service/` only.
- The user runs both machines, supplies representative videos, and validates
  results/business behavior.
- Both agents review `API_CONTRACT.md` and `DECISIONS.md` before production code.
- P0 work preempts P1/P2 work.
- Every completed task includes a run command, a verification method, and any
  environment variables it introduced.

## 2. Immediate coordination tasks

| ID | Priority | Owner | Status | Task | Done when |
| --- | --- | --- | --- | --- | --- |
| C0 | P0 | Codex | DONE | Draft four coordination documents | Files exist and are internally consistent |
| A0 | P0 | Antigravity | DONE | Review API/decisions | Comments cover pose schema, errors, artifacts, scoring boundary |
| U0 | P0 | User | TODO | Confirm remaining lecturer ambiguities | Video minimum/edit rules recorded |
| C1 | P0 | Codex | DONE | Apply agreed review changes and freeze v0.1 | Reviewed changes are incorporated and v0.1 is marked frozen |

## 3. Technical spikes — complete before committing to models

| ID | Priority | Owner | Status | Task | Done when |
| --- | --- | --- | --- | --- | --- |
| A1 | P0 | Antigravity/User | DONE | Run portable TCPFormer spike in Colab | Tesla T4 benchmark exported with VRAM, latency, checkpoint and validated artifacts |
| A2 | P0 | Antigravity | DONE | Verify COCO-17 to H36M-17 conversion | Fixture produces plausible fixed-order 3D joints |
| U1 | P0 | User | TODO | Prepare videos | One GV/HV pair plus one invalid/no-person case available |
| C2 | P0 | Codex | DONE | Reused backend startup audit | Dependencies, migrations, media flow, tests and removable cloud deps documented |

A1 passed. Keep the Pose2D/DTW fallback as an offline recovery mode, not the
primary real pipeline.

## 4. Delivery plan

### Days 1–2 — contract, repositories, runnable skeleton

| ID | Owner | Status | Task |
| --- | --- | --- | --- |
| C3 | Codex | DONE | Import Mercari-server into `backend/` with source history/reference documented |
| C4 | Codex | DONE | Create `frontend/` React/Vite skeleton |
| A3 | Antigravity | DONE | Create FastAPI `ai-service/` skeleton with health/job/artifact routes |
| A4 | Antigravity | DONE | Implement deterministic `AI_MODE=mock` lifecycle and fixtures |
| C5 | Codex | DONE | Add environment examples without secrets |
| C6 | Codex | DONE | Add root development/run instructions |

Milestone M1: health check and mock job complete from a command-line client.

`A3` and `A4` are complete and independently verified by the AI test suite.
Real checkpoint acceptance (`A1`/`A7`) remains independent of mock integration.

### Days 3–4 — backend vertical slice

| ID | Owner | Status | Task |
| --- | --- | --- | --- |
| C7 | Codex | DONE | Run PostgreSQL migrations and seed GV/HV/SystemBot users |
| C8 | Codex | DONE | Make local media upload/download work without Cloudinary |
| C9 | Codex | DONE | Add durable AI job/reference artifact records |
| C10 | Codex | DONE | Implement reference/grading orchestration and polling |
| C11 | Codex | DONE | Persist mock score/comment/detailMistakes/artifacts |
| C12 | Codex | DONE | Add integration tests using mock AI |

Milestone M2: API-only upload-to-automatic-comment flow passes.

### Days 5–6 — minimal web experience

| ID | Owner | Status | Task |
| --- | --- | --- | --- |
| C13 | Codex | DONE | Login and GV/HV navigation |
| C14 | Codex | DONE | Teacher create/reference upload page |
| C15 | Codex | DONE | Student exercise list and submission page |
| C16 | Codex | DONE | Processing progress and retry/error UI |
| C17 | Codex | DONE | Score, mistakes, timeline, and report view |

Milestone M3: complete browser demo against mock AI.

M3 verified locally on 2026-12-14: production frontend build passed and the
seeded GV/HV flow completed right-only reference upload, left-only student
submission, progress polling, score generation, durable HTML/ZIP storage, and
authenticated HTTP 200 report retrieval against `AI_MODE=mock`.

### Days 7–9 — real AI MVP

| ID | Owner | Status | Task |
| --- | --- | --- | --- |
| A5 | Antigravity | DONE | Video validation, download, sampling, person selection |
| A6 | Antigravity | DONE | Pose2D adapter and canonical mapping |
| A7 | Antigravity | DONE | TCPFormer official 81-frame checkpoint adapter plus documented fallback |
| A8 | Antigravity | DONE | Normalization, DTW, explainable score, mistakes/timeline |
| A9 | Antigravity | DONE | HTML/result/pose/ZIP renderers |
| A10 | Antigravity | DONE | Queue concurrency=1 and interrupted-job recovery |
| C18 | Codex/User | TODO | Clone onto friend's GPU PC, reproduce fixtures, integrate local worker, and validate output schema |

Milestone M4: one real GV/HV video pair produces a persisted report.

### Days 10–11 — hardening and P1 essentials

| ID | Owner | Status | Task |
| --- | --- | --- | --- |
| C19 | Codex | TODO | Upgrade add/edit post to retain left-only/right-only/two videos |
| C20 | Codex | TODO | Validate response-code compatibility and old API behavior |
| C21 | Codex | TODO | Add no-network, invalid-video, no-person, and AI-failure paths |
| A11 | Antigravity | TODO | Test long/short/portrait/landscape clips within agreed limits |
| C22 | Codex | TODO | Add like/comment/report only if M4 remains stable |

Milestone M5: controlled failures show useful messages and never corrupt posts.

### Days 12–14 — defense readiness

| ID | Owner | Status | Task |
| --- | --- | --- | --- |
| C23 | Codex | TODO | One-command or documented final setup on friend's GPU PC |
| C24 | Codex | TODO | Full regression and fresh-database rehearsal |
| U2 | User | TODO | Rehearse real demo and time every step |
| U3 | User | TODO | Record fallback demo video and preserve known-good artifacts |
| C25 | Codex | TODO | Architecture/API/database diagrams and report evidence |
| C26 | Codex | TODO | Tag known-good defense build |

Milestone M6: two consecutive rehearsals complete without manual database edits.

## 5. Verified AI implementation evidence

- On 2026-12-14, Codex independently ran all `ai-service` tests with a
  workspace-local pytest temporary directory: **27 passed, 1 deprecation
  warning**.
- Commit `35ae698` is on `master`/`origin/master` and is limited to
  `ai-service/`. The same **27/27** suite was reported passing on Colab Linux.
- Colab Spike A1 passed on Tesla T4 using YOLO11s-pose and official TCPFormer:
  229.35 MB reported peak VRAM, approximately 3.45 seconds warm processing per
  8-second clip, 13.06 seconds cold start plus two clips, and validated 3D
  H36M-17/result/HTML/ZIP outputs.
- The seven-cell Colab notebook is a thin launcher/test harness.
- Core and spike modules contain no Colab-specific `/content` paths and add no
  tunnel integration.
- `U1` real dance-pair threshold tuning, `A11` edge-case clips, and `C18` final
  local-GPU migration remain open; they do not block `C2–C17`.

## 6. Backlog after P0

| ID | Priority | Owner | Task |
| --- | --- | --- | --- |
| B1 | P1 | Both | Independently grade two monocular views and aggregate |
| B2 | P2 | Antigravity | Non-convex synchronized two-view fusion |
| B3 | P2 | Antigravity | WHAM/GVHMR adapter |
| B4 | P1 | Codex | Improved Facebook-like feed interactions |
| B5 | P2 | Codex | Chat and push notifications |
| B6 | P2 | Codex | Full admin and advanced search |

## 7. Definition of done

### Contract freeze

- Both agents reviewed the same commit.
- Mock service passes examples and errors in `API_CONTRACT.md`.
- Canonical pose fixture validates against the schema.

### AI task

- Works through the HTTP contract, not a notebook-only interface.
- Has deterministic test fixtures.
- Reports progress and standardized errors.
- Does not exceed concurrency one in real mode.
- Produces valid HTML, ZIP, result JSON, and pose JSON.

### Application task

- Has validation and authorization tests where relevant.
- Does not require Cloudinary/Elasticsearch for the P0 demo.
- Shows loading, retry, and failure states.
- Persists results and survives AI-service restart.

### Defense build

- Fresh start instructions are verified.
- No secrets or machine-specific absolute paths are committed.
- A real demo and deterministic fallback are available.
- The user can explain the pipeline, database, contract, DTW, score, and known
  limitations without relying on an agent during defense.

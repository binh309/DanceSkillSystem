# Dance Skill System — Technical Decisions

This is a lightweight architecture decision log. `Accepted` decisions are the
default until explicitly replaced. `Provisional` decisions require a spike or
joint review before becoming accepted.

## D-001 — Build the IT4409 web + local-host track

- Status: Accepted
- Decision: Build a web client and local PC services. Do not build the IT4788
  mobile application as the primary deliverable.
- Reason: The user confirmed IT4409; slide 42 assigns Pose3D, grading, automatic
  comment, and result display to the local host/browser solution.

## D-002 — Optimize for one-person/two-week delivery

- Status: Accepted
- Decision: The teacher-reference-to-student-report vertical slice has priority
  over the breadth of social-network features.
- Consequence: Chat, push, advanced admin/search, and true multiview fusion are
  deferred until the grading MVP is stable.

## D-003 — Reuse Mercari-server

- Status: Accepted
- Decision: Clone and adapt the existing NestJS backend rather than rebuilding
  authentication, courses, posts, comments, and media from scratch.
- Observed stack: NestJS 11, TypeScript, PostgreSQL/Prisma, Elasticsearch,
  Cloudinary/FFmpeg, and Socket.IO.
- Consequence: PostgreSQL remains the relational database. Elasticsearch and
  Cloudinary become optional for the local MVP so external services cannot
  block the demo.

## D-004 — Separate AI behind a versioned HTTP job API

- Status: Accepted
- Decision: NestJS owns business state; FastAPI owns compute. They communicate
  using `POST /v1/jobs`, `GET /v1/jobs/{jobId}`, `GET /v1/health`, and artifact
  HTTP endpoints.
- Reason: Long-running inference must not hold an upload request open. The job
  boundary also supports mock/real modes and future model replacement.

## D-005 — Backend owns durable artifacts

- Status: Accepted
- Decision: AI serves temporary artifacts; after completion the backend
  downloads and stores `pose3d.json`, `report.html`, and `report.zip`.
- Reason: The assignment requires server-side reference pose storage and ZIP
  submission, and AI-worker restarts must not destroy published results.
- Consequence: Stored database URLs point to backend-owned resources, not the
  temporary AI worker.

## D-006 — Never exchange machine-local file paths

- Status: Accepted
- Decision: Cross-machine inputs and outputs use downloadable HTTP URLs or
  multipart transfer. Artifact URLs are relative or based on `PUBLIC_BASE_URL`.
- Reason: Windows and WSL paths are meaningless to the other machine and
  hardcoded `localhost` points at the wrong host across the LAN.

## D-007 — Support left-only, right-only, and two-video data shapes

- Status: Accepted
- Decision: At least one source video is required. The contract and database
  retain separate `left` and `right` originals.
- Consequence: P0 grades one video. P1 may grade two monocular streams and
  aggregate. True two-view fusion is P2.

## D-008 — AI implementation uses adapters

- Status: Accepted
- Decision: Define replaceable adapters for Pose2D, Pose3D, alignment/scoring,
  and reporting. No model-specific objects cross the public API boundary.
- Reason: TCPFormer, WHAM/GVHMR, and two-view fusion have different setup and
  resource risks. The backend contract must survive a model change.

## D-009 — Provisional real-mode baseline is YOLO-pose + TCPFormer

- Status: Provisional; gated by Spike A1
- Decision: Start with a lightweight YOLO-pose detector and the official
  TCPFormer 2D-to-3D temporal lifter. Use an 81-frame checkpoint first if it is
  compatible with the canonical input pipeline.
- Verified facts: the official TCPFormer implementation is MIT-licensed and
  documents Python 3.10, PyTorch 2.2.1, and CUDA 12.1. It evaluates pretrained
  81/243-frame checkpoints on Human3.6M/MPI-INF-3DHP-style inputs.
- Not yet verified: actual Colab runtime VRAM, selected checkpoint compatibility,
  in-the-wild quality, and end-to-end latency. No fixed GPU/VRAM claim is
  accepted until measured by A1.
- Acceptance gate: one supplied exercise video completes in Colab without OOM,
  emits valid H36M-17 frames, and the same fixture is later reproduced on the
  final local GPU machine.
- Fallback: retain Pose2D + angle/DTW grading and a precomputed Pose3D fixture
  while fixing the lifter. WHAM/GVHMR is not the first two-week dependency.

## D-010 — GPU concurrency is one

- Status: Accepted
- Decision: Real-mode worker runs exactly one GPU job at a time.
- Reason: Sequential processing minimizes OOM risk across variable Colab and
  local GPU hardware and is sufficient for a classroom demo.

## D-011 — Provide deterministic mock and real modes

- Status: Accepted
- Decision: `AI_MODE=mock` runs CPU-only with fixtures and valid sample
  HTML/ZIP/pose artifacts. `AI_MODE=real` loads actual adapters.
- Consequence: Backend/frontend development never waits for the GPU PC. Mock
  behavior mirrors the real job states and error shapes.

## D-012 — Use Colab for development and a local GPU for deployment

- Status: Accepted
- Decision: Develop, benchmark, and export real-AI fixtures interactively in
  Google Colab. Deploy the identical reusable Python/FastAPI project on a
  friend's local GPU computer for integration and defense.
- Constraints: Colab is not exposed as a public web service; no tunnel,
  Colab-only core path, `/v1/uploads`, or Cloudinary dependency is introduced.
- Reason: Colab removes early driver risk while final local deployment preserves
  the IT4409 localhost requirement and avoids runtime/Internet dependence.

## D-013 — Canonical pose is versioned H36M-17

- Status: Accepted at schema/mapper level; checkpoint verification pending A1
- Decision: Exchange root-relative normalized `h36m_17` pose JSON. Every frame
  has a fixed ordered set of 17 named joints plus confidence.
- Reason: TCPFormer checkpoints are based on Human3.6M-style 3D estimation.
- Evidence: A2 mapper fixtures and contract tests pass. Exact checkpoint
  preprocessing and output plausibility remain part of A1/A7 validation.

## D-014 — Store structured grading details in existing text column

- Status: Accepted
- Decision: Store a versioned JSON string containing `mistakes`, `timeline`,
  and durable artifacts in Prisma `Comment.detailMistakes`. Preserve support
  for old plain-text values.
- Reason: This reuses the existing schema while avoiding irreversible flattening
  of structured results.

## D-015 — Scoring is explainable and configuration-driven

- Status: Accepted implementation; empirical tuning pending
- Decision: Align temporal sequences with DTW, compare normalized joint angles
  and/or joint vectors, then compute a 0–100 weighted score. Report thresholds
  and weights live in configuration and appear in `result.json`.
- Non-goal: Claiming medically authoritative or competition-grade assessment.

## D-016 — Polling is the MVP progress mechanism

- Status: Accepted
- Decision: Backend polls the AI job; frontend polls the backend. WebSocket/SSE
  is optional after P0.
- Reason: Polling is easier to debug and sufficient for one concurrent job.

## D-017 — Git and merge ownership

- Status: Accepted
- Decision: Codex integrates and merges. Agents work on separate branches and
  directory ownership. Contract changes require review before implementation.
- Suggested branches: `codex/app-stack` and `antigravity/ai-service`.

## D-018 — Media limits and artifact retention

- Status: Accepted for contract v0.1
- Decision: Accept validated `.mp4`, `.mov`, and `.webm`; maximum `100 MB` per
  input; duration `3..120` seconds; target FPS defaults to 15 and allows 10..30.
  Temporary AI artifacts default to 24-hour retention.
- Note: The 3-second AI floor does not resolve the assignment's crossed-out
  10-second UI/business-rule ambiguity.

## D-019 — Initial scoring defaults are versioned

- Status: Accepted for MVP; empirical tuning expected
- Decision: Use DTW with 70% joint-angle and 30% normalized-position weighting.
  Initial deviation thresholds are 10/20/35 for low/medium/high severity.
- Consequence: The effective scoring configuration is stored in `result.json`.
  Any semantic change increments its version.

## D-020 — Windows 10 WSL2 NAT forwarding is conditional

- Status: Conditional fallback
- Decision: If the original Windows 10 machine is used, real AI binds `0.0.0.0`
  inside WSL2. The Windows 10 host maintains
  a `netsh interface portproxy` rule to the current WSL IP and a Private-profile
  firewall rule. The Windows 11 media backend also binds `0.0.0.0` for worker
  downloads over the LAN.
- Reason: WSL mirrored networking requires Windows 11 22H2 or newer; Windows 10
  uses NAT. WSL IP changes must be handled by setup/start scripts.

## D-021 — AI core is runtime-portable

- Status: Accepted
- Decision: Pose2D, Pose3D, scoring, video I/O, and reporting live in ordinary
  Python modules independent of notebooks and FastAPI. The Colab notebook is a
  thin launcher. Device selection supports `auto`, `cuda`, and `cpu`; dependency
  and checkpoint versions are pinned or recorded.
- Reason: The same tested implementation must move from Colab to an unknown
  local GPU machine without application or API changes.

## Open decisions before production code

- Whether the crossed-out 10-second minimum is still required by the lecturer.
- Exact teacher/reference edit behavior after student submissions exist.
- Colab A1 result, TCPFormer checkpoint, and canonical preprocessing.
- Final friend's-GPU operating system, GPU model/VRAM, and local setup result.
- Empirical validation/tuning of the accepted initial score thresholds.

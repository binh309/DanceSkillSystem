# Dance Skill AI Service (`ai-service/`)

FastAPI compute worker implementing **API Contract v0.1** (`../API_CONTRACT.md`).

- **`AI_MODE=mock`**: CPU-only deterministic lifecycle, canonical H36M-17 `pose3d.json`, self-contained offline `report.html`, and `report.zip` (for daily development & backend/frontend integration on Windows 11 without GPU).
- **`AI_MODE=real`**: GPU pipeline adapter boundary for Windows 10 WSL2/Ubuntu + RTX 2060 6 GB (single-job GPU queue `concurrency = 1`).

---

## 1. Quick Start (Mock Mode — Windows 11 / Linux)

```powershell
cd ai-service
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Health check (unauthenticated):

```powershell
curl.exe http://127.0.0.1:8000/v1/health
```

---

## 2. Verification & Tests

Run the full automated contract + canonical pose test suite (`A2` + `A3` + `A4`):

```powershell
cd ai-service
.\.venv\Scripts\pytest -v
```

Run standalone Spike `A2` COCO-17 → H36M-17 fixture verification:

```powershell
cd ai-service
.\.venv\Scripts\python spikes\verify_coco_to_h36m.py
```

### Deterministic Mock Failure Triggers (for Backend/Frontend Tests `C12` / `C21`)

In `AI_MODE=mock`, include any of these marker substrings in `subjectId` or any input URL to deterministically simulate failure paths:

| Marker substring | Failing stage | Error code | Retryable |
| --- | --- | --- | --- |
| `fail-download` | `downloading` | `VIDEO_DOWNLOAD_FAILED` | `true` |
| `fail-invalid-video` | `validating` | `INVALID_VIDEO` | `false` |
| `fail-no-person` | `pose2d` | `NO_PERSON_DETECTED` | `false` |
| `fail-ref-invalid` | `alignment` | `REFERENCE_POSE_INVALID` | `false` |

---

## 3. Environment Variables

| Variable | Default | Description |
| --- | --- | --- |
| `AI_MODE` | `mock` | `mock` (CPU fixtures) or `real` (GPU pipeline) |
| `AI_HOST` | `0.0.0.0` | Bind host (`0.0.0.0` for LAN access) |
| `AI_PORT` | `8000` | HTTP listen port |
| `AI_API_KEY` | `""` | Shared secret checked via `X-API-Key` header on `/v1/jobs*` and `/v1/artifacts*` (required in `real` mode) |
| `PUBLIC_BASE_URL` | `""` | Optional public URL prefix; leave blank to return relative `/v1/...` paths |
| `STORAGE_DIR` | `./data` | Directory for SQLite job store (`jobs.sqlite3`) and temporary artifacts |
| `ARTIFACT_RETENTION_HOURS` | `24` | Retention window before completed/failed job artifacts are cleaned up |
| `MAX_QUEUE_SIZE` | `20` | Max queued + running jobs before returning HTTP `429` |
| `MOCK_STEP_DELAY_MS` | `150` | Artificial per-stage delay in mock mode (`0` for instant tests) |
| `MAX_VIDEO_SIZE_MB` | `100` | Max input video size enforced during download |
| `MIN_VIDEO_DURATION_SEC` | `3` | AI processing minimum video duration |
| `MAX_VIDEO_DURATION_SEC` | `120` | AI processing maximum video duration |
| `DOWNLOAD_TIMEOUT_SEC` | `60` | Per-download timeout |
| `JOB_TIMEOUT_SEC` | `300` | Per-job execution timeout |
| `DEFAULT_TARGET_FPS` | `15` | Default frame sampling rate (`10..30`) |
| `POSE2D_MODEL` | `yolo11s-pose.pt` | YOLO-pose weights for real mode |
| `TCPFORMER_REPO_DIR` | `""` | Cloned official TCPFormer repository path (WSL2 real mode) |
| `TCPFORMER_CHECKPOINT` | `""` | Path to verified TCPFormer checkpoint (WSL2 real mode) |

---

## 4. Spike A1 Instructions (RTX 2060 6 GB — WSL2/Ubuntu)

On the Windows 10 GPU machine inside WSL2/Ubuntu:

```bash
cd ai-service
python3.10 -m venv .venv-gpu
source .venv-gpu/bin/activate
pip install torch==2.2.1 torchvision==0.17.1 --index-url https://download.pytorch.org/whl/cu121
pip install -r requirements-real.txt
python spikes/spike_tcpformer.py --video /path/to/teacher_sample.mp4 --fps 15 --yolo-model yolo11s-pose.pt
```

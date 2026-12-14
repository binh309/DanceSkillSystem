# Dance Skill AI Service (`ai-service/`)

Portable FastAPI compute worker implementing frozen **API Contract v0.1** (`../API_CONTRACT.md`).

- **`AI_MODE=mock`**: CPU-only deterministic lifecycle, canonical H36M-17 `pose3d.json`, self-contained offline `report.html`, and `report.zip` (daily development & backend/frontend integration without GPU).
- **`AI_MODE=real`**: Reusable Python pipeline (`A5`–`A9`: streamed video download/validation → YOLO-pose Pose2D → TCPFormer Pose3D or documented 2D fallback → DTW scoring → HTML/ZIP renderer) with automatic `cuda`/`cpu` selection and single-job GPU queue (`concurrency = 1`).
- **Colab dev/testing**: Thin notebook [notebooks/colab_gpu_dev_and_spike.ipynb](notebooks/colab_gpu_dev_and_spike.ipynb) tests Spike `A1` and internal FastAPI `TestClient` only (no tunnels, no Cloudinary, no `/content/...` paths in `app/`).
- **Final deployment**: Clone the exact same `ai-service/` onto the local GPU PC and run `uvicorn` locally.

---

## 1. Quick Start (Mock Mode — Dev Laptop)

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

## 2. Quick Start (Real Mode — Local GPU PC or Colab)

Recommended pinned environment (Python 3.10 + PyTorch 2.2.1 CUDA 12.1 per `D-009`):

```bash
cd ai-service
python3.10 -m venv .venv-gpu
source .venv-gpu/bin/activate
pip install torch==2.2.1 torchvision==0.17.1 --index-url https://download.pytorch.org/whl/cu121
pip install -r requirements-real.txt
cp .env.example .env
# Edit .env: AI_MODE=real, AI_DEVICE=auto, AI_API_KEY=<secret>,
#            POSE3D_BACKEND=tcpformer (or fallback_2d),
#            TCPFORMER_REPO_DIR=..., TCPFORMER_CHECKPOINT=..., TCPFORMER_CONFIG=...
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

---

## 3. Verification & Tests

Run the full automated contract + `A2`/`A5`/`A6`/`A7`/`A8`/`A9` test suite:

```powershell
cd ai-service
.\.venv\Scripts\python.exe -m pytest -v
```

Run standalone Spike `A2` COCO-17 → H36M-17 verification:

```powershell
cd ai-service
.\.venv\Scripts\python.exe spikes\verify_coco_to_h36m.py
```

Run Spike `A1` benchmark & fixture export (Colab or local GPU PC):

```bash
python spikes/spike_tcpformer.py \
  --video /path/to/teacher.mp4 \
  --student /path/to/student.mp4 \
  --fps 15 \
  --yolo-model yolo11s-pose.pt \
  --pose3d-backend tcpformer \
  --tcpformer-repo /path/to/TCPFormer \
  --tcpformer-ckpt /path/to/tcpformer_81.bin \
  --out-dir spikes/a1_export
```

### Deterministic Mock Failure Triggers (for Backend/Frontend Tests `C12` / `C21`)

In `AI_MODE=mock`, include any marker substring in `subjectId` or any input URL:

| Marker substring | Failing stage | Error code | Retryable |
| --- | --- | --- | --- |
| `fail-download` | `downloading` | `VIDEO_DOWNLOAD_FAILED` | `true` |
| `fail-invalid-video` | `validating` | `INVALID_VIDEO` | `false` |
| `fail-no-person` | `pose2d` | `NO_PERSON_DETECTED` | `false` |
| `fail-ref-invalid` | `alignment` | `REFERENCE_POSE_INVALID` | `false` |

---

## 4. Environment Variables

| Variable | Default | Description |
| --- | --- | --- |
| `AI_MODE` | `mock` | `mock` (CPU fixtures) or `real` (production adapters) |
| `AI_DEVICE` | `auto` | `auto` (`cuda:0` if available else `cpu`), `cuda`, or `cpu` |
| `AI_HOST` | `0.0.0.0` | Bind host (`0.0.0.0` for LAN access) |
| `AI_PORT` | `8000` | HTTP listen port |
| `AI_API_KEY` | `""` | Shared secret checked via `X-API-Key` (required in `real` mode) |
| `PUBLIC_BASE_URL` | `""` | Optional public URL prefix; leave blank for relative `/v1/...` paths |
| `STORAGE_DIR` | `./data` | Directory for SQLite job store (`jobs.sqlite3`) and temporary artifacts |
| `ARTIFACT_RETENTION_HOURS` | `24` | Retention window before expired artifacts are removed |
| `MAX_QUEUE_SIZE` | `20` | Max queued + running jobs before returning HTTP `429` |
| `MOCK_STEP_DELAY_MS` | `150` | Per-stage delay in mock mode (`0` for instant tests) |
| `MAX_VIDEO_SIZE_MB` | `100` | Max input video size enforced during streamed download |
| `MIN_VIDEO_DURATION_SEC` | `3` | AI processing minimum video duration |
| `MAX_VIDEO_DURATION_SEC` | `120` | AI processing maximum video duration |
| `DOWNLOAD_TIMEOUT_SEC` | `60` | Per-download HTTP timeout |
| `JOB_TIMEOUT_SEC` | `300` | Per-job execution timeout |
| `DEFAULT_TARGET_FPS` | `15` | Default sampling FPS (`10..30`) |
| `POSE2D_MODEL` | `yolo11s-pose.pt` | Pinned YOLO-pose weights for real mode |
| `POSE3D_BACKEND` | `auto` | `auto`, `tcpformer`, or `fallback_2d` (D-009 fallback) |
| `TCPFORMER_REPO_DIR` | `""` | Local path to cloned official TCPFormer repo |
| `TCPFORMER_CHECKPOINT` | `""` | Local path to verified TCPFormer 81/243-frame checkpoint |
| `TCPFORMER_CONFIG` | `""` | Optional TCPFormer YAML config path |
| `TCPFORMER_CLIP_LEN` | `81` | Sliding-window length (`81` or `243`) |

# Dance Skill System (IT4409)

This repository contains three applications:

- `backend/`: reused NestJS/PostgreSQL course and post server.
- `frontend/`: web client (created in C4).
- `ai-service/`: FastAPI pose analysis worker with mock and real modes.

The normal development configuration runs everything on the Windows 11 laptop
with `AI_MODE=mock`. Google Colab is used to validate the real GPU pipeline; the
same AI service can later be cloned to a friend's local GPU computer.

## Prerequisites

- Git
- Node.js 22 LTS (22.13 or newer)
- PostgreSQL 16 or newer
- Python 3.10-3.12 for the AI service

Docker is optional. The current development computer already has PostgreSQL 16
installed as a Windows service, so Docker is not required.

## 1. Prepare PostgreSQL

Connect with your PostgreSQL administrator account and create a development
role/database. Choose your own password and use the same value in
`backend/.env`:

```sql
CREATE ROLE dance_skill WITH LOGIN PASSWORD 'your-local-password';
CREATE DATABASE dance_skill OWNER dance_skill;
```

## 2. Run the backend

```powershell
cd backend
Copy-Item .env.example .env
# Edit DATABASE_URL in .env before continuing.
npm ci
npm run prisma:generate
npm run prisma:migrate
npm run prisma:seed
npm run start:dev
```

Uploaded videos and images are stored under `backend/storage/media/` in local
development. The directory is ignored by Git. Cloudinary and the inherited
remote media server are optional adapters and are not required for the MVP.

The inherited API currently uses `http://127.0.0.1:3000/it4788`. The prefix is
kept temporarily for compatibility and will be handled deliberately during the
frontend integration.

Development accounts created by the idempotent seed:

| Role | Phone | Password |
| --- | --- | --- |
| Teacher (GV) | `0900000001` | `Dance123` |
| Student (HV) | `0900000002` | `Dance123` |

These are local demo credentials only.

## 3. Run the AI service in mock mode

```powershell
cd ai-service
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Verify it from another terminal:

```powershell
curl.exe http://127.0.0.1:8000/v1/health
```

## 4. Run the frontend

Keep the backend and AI service running, then open a third PowerShell window:

```powershell
cd frontend
npm ci
npm run dev
```

Open `http://127.0.0.1:5173`. The login screen includes the seeded teacher and
student accounts. Teachers can upload a one- or two-view reference; students
can select it, upload a performance, follow AI progress, retry a failed grading
job, and open the stored HTML/ZIP report.

Set `VITE_API_BASE_URL` only when the backend is not available at the default
`http://127.0.0.1:3000/it4788` address. See `frontend/.env.example`.

## 5. Verify backend-to-AI integration

Keep the mock AI service running, then open another PowerShell window:

```powershell
cd backend
$env:RUN_MOCK_AI_INTEGRATION='true'
npm run test:ai-integration
```

This creates temporary teacher/student posts, runs the frozen reference and
grading job flow, verifies the stored score and structured feedback, then
removes the temporary database posts. AI artifacts are backend-owned under
`backend/storage/ai-artifacts/` and are ignored by Git.

## Verification

```powershell
cd backend
npm run prisma:generate
npm run build
npm run lint:check
npm test -- --runInBand
```

```powershell
cd ai-service
.\.venv\Scripts\python.exe -m pytest -v
```

```powershell
cd frontend
npm run build
```

Architecture and contract details are in `ARCHITECTURE.md`, `API_CONTRACT.md`,
`DECISIONS.md`, and `BACKEND_AUDIT.md`.


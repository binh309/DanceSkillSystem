# Reused Backend Audit

## Provenance

- Upstream: `https://github.com/ngocbityta/Mercari-server.git`
- Audited/imported upstream revision: `8349be34c75367da533c614a9d2b96616448b681`
- Import method: squashed Git subtree at `backend/`
- Import date: 2026-12-14

The upstream application is a NestJS 11/TypeScript server using PostgreSQL via
Prisma, Elasticsearch, Cloudinary/FFmpeg, and Socket.IO. Its existing user,
course, enrollment, post, comment, notification, and media concepts are useful
for this project, so adapting it is lower risk than rebuilding them in two
weeks.

## Verification baseline

The following checks were run against the exact upstream revision before it was
imported:

1. `npm ci --ignore-scripts --prefer-offline --no-audit --no-fund`
2. `npx prisma generate` (requires `DATABASE_URL` to be present)
3. `npm run build`
4. `npm run lint:check`
5. `npm test -- --runInBand`

Results:

- Build: passed after generating the Prisma client.
- Lint: passed with 0 errors and 121 inherited warnings.
- Tests: 30/30 suites passed; 311 tests passed and 2 were skipped.
- Some passing tests log caught errors because their mocks omit optional
  notification/search collaborators. These logs are noisy but do not fail the
  suite.
- A clean install does not automatically generate the Prisma client. Always
  create `.env`, then run `npm run prisma:generate` before build, test, or
  startup; otherwise TypeScript reports many misleading missing-model errors.

Use Node.js 22 LTS (at least 22.13) for the project. The audit machine had Node
20.16, while transitive dependencies declare newer Node requirements.

## Runtime findings

| Area | Current upstream behavior | Project action |
| --- | --- | --- |
| Database | PostgreSQL with 16 Prisma migrations and a SystemBot migration | Fresh local migration and idempotent GV/HV/SystemBot seed passed in C7 |
| Media | Upload/stream originally relied on a separate `MEDIA_BASE_URL` | Local filesystem upload/range-streaming implemented in C8; cloud adapters remain optional |
| Search | Elasticsearch client is always created and startup may wait about 60 seconds | Make Elasticsearch optional so local startup is immediate |
| Pose grading | Calls the older `/v1/pose-grade/jobs` flow, requires both views, and polls only three times | Replace with frozen `POST /v1/jobs` and `GET /v1/jobs/{jobId}` contract in C10 |
| API prefix | Hardcoded as `/it4788` | Preserve temporarily for client compatibility, then expose/document the IT4409 route deliberately |
| Containers | Upstream Compose targets GHCR, Traefik, an external network, and mandatory Elasticsearch | Provide a small local-development PostgreSQL setup |
| Configuration | Upstream `.env.example` is incomplete and its DB values disagree with Compose | Replace with one documented local configuration in C5/C6 |

## Security finding

The upstream media service contained hardcoded Cloudinary credential fallbacks.
They were removed immediately after import; cloud mode now requires explicit
environment variables. Because the values existed in upstream Git history, the
upstream owner should rotate/revoke those credentials. This repository must
never commit real credentials or a populated `.env` file.

## Reuse boundary

We will reuse authentication, users, courses, enrollment, posts, comments,
notifications, PostgreSQL models/migrations, and the basic media controllers.
Elasticsearch, Cloudinary, production Traefik configuration, and the old pose
grading client are not required for the local MVP and must not block startup or
the defense demo.


# Dance Skill AI Service — API Contract v0.1

Status: **frozen v0.1 after Codex + Antigravity review**. Production
implementation must not diverge from this document without recording a decision.

## 1. Conventions

- Base path: `/v1`.
- Content type: `application/json` unless stated otherwise.
- JSON field names use `camelCase`.
- Times use UTC ISO 8601, for example `2026-12-10T08:15:30Z`.
- IDs are opaque strings; clients must not parse their structure.
- Score range is `0.0` to `100.0`.
- Progress range is integer `0` to `100` and never decreases.
- Backend-to-AI requests include `X-API-Key` outside mock-only local tests.
- Job creation includes `Idempotency-Key`. Repeating the same key and payload
  returns the original job; using the key with a different payload is `409`.
- An explicit user retry of a failed job always uses a new idempotency key. A
  transport retry for the same intended creation reuses the original key.
- The backend polls job state. Callbacks/WebSockets are outside the MVP.

## 2. URL and network rules

- Never send `C:\...`, `/home/...`, `localhost`, or another machine-local path
  as a media/artifact value.
- Input video and reference URLs must be downloadable by the AI machine.
- Artifact values returned by the AI service are either relative `/v1/...`
  paths or absolute URLs built from `PUBLIC_BASE_URL`.
- The backend resolves relative paths against its configured AI base URL.
- The backend downloads completed `pose3d` and `report.zip` artifacts into its
  own durable storage. It may proxy HTML for display, but must retain a durable
  copy so results survive an AI-service restart.

## 3. Health

### `GET /v1/health`

This endpoint is unauthenticated so deployment probes and the UI/backend can
diagnose connectivity. All job and artifact endpoints require `X-API-Key`.

Response `200 OK` when ready:

```json
{
  "status": "ok",
  "mode": "mock",
  "gpuAvailable": false,
  "queuedJobs": 0,
  "runningJobs": 0,
  "version": "0.1.0"
}
```

`status` is `ok` when the process can accept work. When a required real-mode
dependency/checkpoint is unavailable, the same shape is returned with
`status: "degraded"` and HTTP `503 Service Unavailable`.

## 4. Create job

### `POST /v1/jobs`

Headers:

```http
Content-Type: application/json
X-API-Key: <secret>
Idempotency-Key: <backend-generated-stable-key>
```

Request:

```json
{
  "jobType": "grading",
  "inputMode": "monocular",
  "subjectId": "student-post-id",
  "referencePoseUrl": "http://192.168.1.20:3000/media/reference-pose.json",
  "videos": {
    "leftUrl": null,
    "rightUrl": "http://192.168.1.20:3000/media/student-right.mp4"
  },
  "metadata": {
    "postId": "student-post-id",
    "courseId": "course-id",
    "exerciseId": "teacher-post-id",
    "exerciseTitle": "Động tác mẫu số 1",
    "authorName": "Nguyễn Văn A"
  },
  "options": {
    "targetFps": 15,
    "generateReport": true
  }
}
```

### Validation rules

- `jobType`: `reference` or `grading`.
- `inputMode`: `monocular` or `multiview`.
- `subjectId`: required; identifies the exercise post or submission post.
- At least one of `videos.leftUrl` and `videos.rightUrl` is required.
- `monocular` accepts left-only, right-only, or both. If both are provided,
  P1 implementations may process both independently.
- `multiview` requires both URLs. True fusion is not required for P0.
- `grading` requires `referencePoseUrl`.
- `reference` requires `referencePoseUrl` to be absent/null.
- Unknown `metadata` keys are ignored. Metadata is display-only and must not
  control authorization or scoring.
- `options.targetFps` defaults to `15` and must be in `10..30`.
- Accepted containers are `.mp4`, `.mov`, and `.webm` after content validation.
- Maximum input size is `100 MB` per video. Accepted duration is `3..120`
  seconds. The 3-second value is the AI processing floor, not a final decision
  about any lecturer/UI minimum-duration rule.
- URLs must be `http` or `https`; size, duration, and content type are enforced
  while downloading rather than trusted from file names or headers.

Response `202 Accepted`:

```json
{
  "jobId": "job_01H...",
  "status": "queued",
  "statusUrl": "/v1/jobs/job_01H...",
  "createdAt": "2026-12-10T08:15:30Z"
}
```

Errors use the format in section 9.

## 5. Get job

### `GET /v1/jobs/{jobId}`

Response while processing:

```json
{
  "jobId": "job_01H...",
  "jobType": "grading",
  "status": "processing",
  "stage": "pose3d",
  "progress": 45,
  "score": null,
  "summaryComment": null,
  "mistakes": [],
  "timeline": [],
  "artifacts": null,
  "error": null,
  "createdAt": "2026-12-10T08:15:30Z",
  "startedAt": "2026-12-10T08:15:31Z",
  "completedAt": null
}
```

Response when completed:

```json
{
  "jobId": "job_01H...",
  "jobType": "grading",
  "status": "completed",
  "stage": "completed",
  "progress": 100,
  "score": 82.4,
  "summaryComment": "Điểm: 82.4/100. Cần cải thiện khuỷu tay trái ở giây 3.2–4.1.",
  "mistakes": [
    {
      "code": "JOINT_ANGLE_DEVIATION",
      "joint": "left_elbow",
      "startMs": 3200,
      "endMs": 4100,
      "severity": "medium",
      "deviation": 18.5,
      "unit": "deg",
      "refTimeMs": 3500,
      "message": "Khuỷu tay trái lệch khoảng 18.5 độ."
    }
  ],
  "timeline": [
    {
      "timeMs": 0,
      "score": 91.2,
      "worstJoint": "right_knee",
      "refTimeMs": 100
    },
    {
      "timeMs": 500,
      "score": 88.7,
      "worstJoint": "left_elbow",
      "refTimeMs": 620
    }
  ],
  "artifacts": {
    "pose3dUrl": "/v1/artifacts/job_01H.../pose3d.json",
    "reportHtmlUrl": "/v1/artifacts/job_01H.../report.html",
    "reportZipUrl": "/v1/artifacts/job_01H.../report.zip"
  },
  "error": null,
  "createdAt": "2026-12-10T08:15:30Z",
  "startedAt": "2026-12-10T08:15:31Z",
  "completedAt": "2026-12-10T08:15:48Z"
}
```

All `startMs`, `endMs`, and `timeMs` values refer to the student/submission
video timeline. Optional `refTimeMs` points to the DTW-aligned reference time.
`severity` is `low`, `medium`, or `high`. `unit` is `deg`, `ms`, or `norm`.
`timeline[].worstJoint` is a canonical joint name or `null` when no single joint
dominates that sample.

Completed `jobType: "reference"` uses the same shape with `score: null`,
`summaryComment: null`, `mistakes: []`, and `timeline: []`.
`artifacts.pose3dUrl` is always present. `reportHtmlUrl` and `reportZipUrl` are
present when `options.generateReport` was `true`, otherwise they are `null`.

### Status values

- `queued`
- `processing`
- `completed`
- `failed`

### Stage values

- `queued`
- `downloading`
- `validating`
- `pose2d`
- `pose3d`
- `alignment`
- `scoring`
- `reporting`
- `completed`
- `failed`

## 6. Artifacts

### `GET /v1/artifacts/{jobId}/pose3d.json`

Returns `application/json` in the canonical pose schema.

### `GET /v1/artifacts/{jobId}/report.html`

Returns `text/html; charset=utf-8`. Metadata and result values are escaped;
arbitrary user HTML/scripts are never embedded.
The document is completely self-contained: inline CSS/JS/data only, with no CDN,
font, image, or API dependency. It must work offline from backend storage and
from inside the extracted ZIP.

### `GET /v1/artifacts/{jobId}/report.zip`

Returns `application/zip` containing at minimum:

```text
report.html
result.json
pose3d.json
```

`result.json` contains the completed job response plus the original sanitized
`metadata` and the effective `scoringConfig`. The AI service retains artifacts
for `ARTIFACT_RETENTION_HOURS`, default `24`, then may remove them. No
acknowledgement endpoint is required; the backend downloads durable copies as
soon as a job completes.

## 7. Canonical Pose3D schema

The initial canonical skeleton is `h36m_17`. Pose2D adapters must explicitly
map their native joints (for example COCO-17) into this order:

```text
pelvis, right_hip, right_knee, right_ankle,
left_hip, left_knee, left_ankle,
spine, thorax, neck, head,
left_shoulder, left_elbow, left_wrist,
right_shoulder, right_elbow, right_wrist
```

Artifact shape:

```json
{
  "schemaVersion": "1.0",
  "skeleton": "h36m_17",
  "poseType": "3d",
  "sourceView": "right",
  "coordinateSystem": "root_relative_right_handed",
  "units": "normalized",
  "normalization": {
    "rootJoint": "pelvis",
    "scaleMethod": "mean_bone_length",
    "facingCanonicalized": false
  },
  "modelInfo": {
    "pose2d": "yolo-pose:<version-or-checkpoint>",
    "pose3d": "tcpformer:<version-or-checkpoint>"
  },
  "fps": 15.0,
  "durationMs": 10000,
  "frames": [
    {
      "index": 0,
      "timeMs": 0,
      "joints": [
        {
          "name": "pelvis",
          "x": 0.0,
          "y": 0.0,
          "z": 0.0,
          "confidence": 0.99
        }
      ]
    }
  ],
  "views": null
}
```

`poseType` is `3d` or `2d_fallback`. `sourceView` is `left`, `right`, `fused`,
or `unknown`. `normalization` records the effective transformation rather than
assuming it from the model name. `modelInfo` records reproducibility identifiers.
For independently processed or fused two-video input, optional `views` is an
array of per-view objects with `sourceView`, `poseType`, `fps`, and `frames`
using the same frame schema. It is `null` for a normal one-view artifact.

All 17 joints are present in every frame. Missing/occluded joints use the
interpolated value when possible and a low confidence; they are never silently
removed, because a changing array shape would corrupt DTW/scoring.

## 8. Backend mapping to Mercari-server

- `score` is stored using the existing comment score field.
- `summaryComment` is stored as the SystemBot comment content or rendered next
  to the score.
- `detailMistakes` is a text column, so the backend stores a versioned JSON
  string rather than a lossy sentence:

```json
{
  "schemaVersion": "1.0",
  "mistakes": [],
  "timeline": [],
  "artifacts": {
    "pose3dUrl": "/backend-owned/path/pose3d.json",
    "reportHtmlUrl": "/backend-owned/path/report.html",
    "reportZipUrl": "/backend-owned/path/report.zip"
  }
}
```

The backend validates this object before serializing it. The frontend must also
handle older plain-text `detailMistakes` values from the reused server.

## 9. Errors

Every non-2xx response and every failed job uses:

```json
{
  "error": {
    "code": "NO_PERSON_DETECTED",
    "message": "No person was detected in the submitted video.",
    "stage": "pose2d",
    "retryable": false
  }
}
```

Initial codes:

| Code | Meaning | Retryable |
| --- | --- | --- |
| `INVALID_REQUEST` | Schema or business validation failed | No |
| `UNAUTHORIZED` | Missing/invalid service API key | No |
| `JOB_NOT_FOUND` | Unknown or expired job ID | No |
| `IDEMPOTENCY_CONFLICT` | Same key used with another payload | No |
| `VIDEO_DOWNLOAD_FAILED` | AI could not download an input | Usually |
| `INVALID_VIDEO` | Unsupported/corrupt/over-limit video | No |
| `NO_PERSON_DETECTED` | No usable person track | No |
| `REFERENCE_POSE_INVALID` | Missing/incompatible reference pose | No |
| `POSE2D_FAILED` | Pose2D adapter failed | Maybe |
| `POSE3D_FAILED` | Pose3D adapter failed | Maybe |
| `SCORING_FAILED` | Alignment/scoring failed | Maybe |
| `REPORT_GENERATION_FAILED` | Artifact rendering failed | Maybe |
| `SERVICE_UNAVAILABLE` | Real-mode dependency/checkpoint unavailable | Yes |
| `INTERNAL_ERROR` | Unexpected service failure | Maybe |

For `status=failed`, `stage` is `failed`, `progress` retains its last value,
and the error object's `stage` identifies the failing stage.

### HTTP status mapping

| HTTP | Use |
| --- | --- |
| `400` | Invalid request, video, URL, range, or reference schema |
| `401` | Missing/invalid `X-API-Key` |
| `404` | Job or artifact not found |
| `409` | Idempotency conflict |
| `413` | Input exceeds `100 MB` |
| `415` | Unsupported media/container |
| `422` | Downloaded input is syntactically valid but unusable |
| `429` | Configured queue capacity exceeded |
| `500` | Unexpected internal failure |
| `503` | Health degraded or service cannot currently accept real jobs |

## 10. Queue and concurrency

- Real-mode GPU concurrency is exactly `1` on the RTX 2060.
- Mock mode may also use `1` to preserve deterministic lifecycle behavior.
- Jobs remain queryable after process completion for the retention window.
- Queue implementation may be in-process for the MVP, but a service restart
  must mark interrupted jobs failed rather than leave them processing forever.
- Artifact retention defaults to 24 hours.

## 11. Initial scoring configuration

The default is configuration-driven and recorded verbatim in `result.json`:

```json
{
  "version": "1.0",
  "alignment": "dtw",
  "targetFps": 15,
  "weights": {
    "jointAngles": 0.7,
    "normalizedPositions": 0.3
  },
  "severityThresholds": {
    "low": 10.0,
    "medium": 20.0,
    "high": 35.0
  }
}
```

Thresholds are initial engineering defaults, not medically authoritative. The
real-AI spike may tune them, but changing them requires a scoring version bump
so stored results remain explainable.

## 12. Frozen assumptions requiring implementation verification

- Confirm YOLO output to H36M-17 mapping expected by the selected TCPFormer
  checkpoint.
- Confirm normalization and axis orientation with a recorded fixture.
- Confirm exact score weighting and mistake thresholds.
- Verify that the configured media limits are enforced during streamed download.
- Verify the default scoring thresholds on the supplied GV/HV fixture pair.

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from app.core.errors import ServiceError
from app.models.schemas import (
    ArtifactsInfo,
    CreateJobRequest,
    ErrorBody,
    ErrorCode,
    JobResponse,
    JobStage,
    JobStatus,
    JobType,
    MistakeItem,
    TimelinePoint,
    utc_now_iso,
)


def _canonical_request_hash(req: CreateJobRequest) -> str:
    canonical = json.dumps(req.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass
class StoredJob:
    job_id: str
    idempotency_key: Optional[str]
    request_hash: str
    request: CreateJobRequest
    response: JobResponse
    updated_at_epoch: float


class JobStore:
    """SQLite-backed job registry with idempotency, recovery, and retention."""

    def __init__(self, db_path: Path, artifacts_dir: Path, retention_hours: float) -> None:
        self._db_path = db_path
        self._artifacts_dir = artifacts_dir
        self._retention_seconds = max(0.0, retention_hours * 3600.0)
        self._lock = threading.RLock()
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._artifacts_dir.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    job_id TEXT PRIMARY KEY,
                    idempotency_key TEXT UNIQUE,
                    request_hash TEXT NOT NULL,
                    request_json TEXT NOT NULL,
                    job_type TEXT NOT NULL,
                    status TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    progress INTEGER NOT NULL,
                    score REAL,
                    summary_comment TEXT,
                    mistakes_json TEXT NOT NULL,
                    timeline_json TEXT NOT NULL,
                    artifacts_json TEXT,
                    error_json TEXT,
                    created_at TEXT NOT NULL,
                    started_at TEXT,
                    completed_at TEXT,
                    updated_at_epoch REAL NOT NULL
                )
                """
            )
            conn.commit()

    def _row_to_stored_job(self, row: sqlite3.Row) -> StoredJob:
        req = CreateJobRequest.model_validate(json.loads(row["request_json"]))
        mistakes = [MistakeItem.model_validate(m) for m in json.loads(row["mistakes_json"])]
        timeline = [TimelinePoint.model_validate(t) for t in json.loads(row["timeline_json"])]
        artifacts = (
            ArtifactsInfo.model_validate(json.loads(row["artifacts_json"]))
            if row["artifacts_json"]
            else None
        )
        error = (
            ErrorBody.model_validate(json.loads(row["error_json"]))
            if row["error_json"]
            else None
        )
        response = JobResponse(
            jobId=row["job_id"],
            jobType=JobType(row["job_type"]),
            status=JobStatus(row["status"]),
            stage=JobStage(row["stage"]),
            progress=int(row["progress"]),
            score=row["score"],
            summaryComment=row["summary_comment"],
            mistakes=mistakes,
            timeline=timeline,
            artifacts=artifacts,
            error=error,
            createdAt=row["created_at"],
            startedAt=row["started_at"],
            completedAt=row["completed_at"],
        )
        return StoredJob(
            job_id=row["job_id"],
            idempotency_key=row["idempotency_key"],
            request_hash=row["request_hash"],
            request=req,
            response=response,
            updated_at_epoch=float(row["updated_at_epoch"]),
        )

    def recover_interrupted_jobs(self) -> int:
        """Mark any queued/processing jobs from a prior process as failed."""
        now_iso = utc_now_iso()
        now_epoch = time.time()
        recovered = 0
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT job_id, stage FROM jobs WHERE status IN (?, ?)",
                (JobStatus.QUEUED.value, JobStatus.PROCESSING.value),
            ).fetchall()
            for row in rows:
                prev_stage = row["stage"]
                err = ErrorBody(
                    code=ErrorCode.INTERNAL_ERROR,
                    message="Job was interrupted by a service restart.",
                    stage=prev_stage,
                    retryable=True,
                )
                conn.execute(
                    """
                    UPDATE jobs
                    SET status = ?, stage = ?, error_json = ?, completed_at = ?, updated_at_epoch = ?
                    WHERE job_id = ?
                    """,
                    (
                        JobStatus.FAILED.value,
                        JobStage.FAILED.value,
                        json.dumps(err.model_dump(mode="json")),
                        now_iso,
                        now_epoch,
                        row["job_id"],
                    ),
                )
                recovered += 1
            conn.commit()
        return recovered

    def count_active(self) -> tuple[int, int]:
        with self._lock, self._connect() as conn:
            queued = conn.execute(
                "SELECT COUNT(*) FROM jobs WHERE status = ?", (JobStatus.QUEUED.value,)
            ).fetchone()[0]
            running = conn.execute(
                "SELECT COUNT(*) FROM jobs WHERE status = ?", (JobStatus.PROCESSING.value,)
            ).fetchone()[0]
        return int(queued), int(running)

    def create_or_get_job(
        self,
        req: CreateJobRequest,
        *,
        idempotency_key: Optional[str],
        max_queue_size: int,
    ) -> tuple[StoredJob, bool]:
        req_hash = _canonical_request_hash(req)
        with self._lock, self._connect() as conn:
            if idempotency_key is not None:
                existing = conn.execute(
                    "SELECT * FROM jobs WHERE idempotency_key = ?", (idempotency_key,)
                ).fetchone()
                if existing is not None:
                    if existing["request_hash"] != req_hash:
                        raise ServiceError(
                            status_code=409,
                            code=ErrorCode.IDEMPOTENCY_CONFLICT,
                            message="Idempotency-Key was already used with a different request payload.",
                            stage="validating",
                            retryable=False,
                        )
                    return self._row_to_stored_job(existing), False

            active_count = conn.execute(
                "SELECT COUNT(*) FROM jobs WHERE status IN (?, ?)",
                (JobStatus.QUEUED.value, JobStatus.PROCESSING.value),
            ).fetchone()[0]
            if int(active_count) >= max_queue_size:
                raise ServiceError(
                    status_code=429,
                    code=ErrorCode.SERVICE_UNAVAILABLE,
                    message=f"Job queue capacity ({max_queue_size}) exceeded. Retry later.",
                    stage="queued",
                    retryable=True,
                )

            job_id = f"job_{uuid.uuid4().hex[:16]}"
            now_iso = utc_now_iso()
            now_epoch = time.time()
            conn.execute(
                """
                INSERT INTO jobs (
                    job_id, idempotency_key, request_hash, request_json, job_type,
                    status, stage, progress, score, summary_comment,
                    mistakes_json, timeline_json, artifacts_json, error_json,
                    created_at, started_at, completed_at, updated_at_epoch
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job_id,
                    idempotency_key,
                    req_hash,
                    json.dumps(req.model_dump(mode="json")),
                    req.jobType.value,
                    JobStatus.QUEUED.value,
                    JobStage.QUEUED.value,
                    0,
                    None,
                    None,
                    "[]",
                    "[]",
                    None,
                    None,
                    now_iso,
                    None,
                    None,
                    now_epoch,
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            return self._row_to_stored_job(row), True

    def get_job(self, job_id: str) -> Optional[StoredJob]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            if row is None:
                return None
            return self._row_to_stored_job(row)

    def mark_started(self, job_id: str) -> None:
        now_iso = utc_now_iso()
        now_epoch = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE jobs
                SET status = ?, started_at = COALESCE(started_at, ?), updated_at_epoch = ?
                WHERE job_id = ?
                """,
                (JobStatus.PROCESSING.value, now_iso, now_epoch, job_id),
            )
            conn.commit()

    def update_progress(self, job_id: str, stage: JobStage, progress: int) -> None:
        clamped = max(0, min(100, int(progress)))
        now_epoch = time.time()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT progress FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            if row is None:
                return
            monotonic = max(int(row["progress"]), clamped)
            conn.execute(
                """
                UPDATE jobs
                SET status = ?, stage = ?, progress = ?, updated_at_epoch = ?
                WHERE job_id = ?
                """,
                (JobStatus.PROCESSING.value, stage.value, monotonic, now_epoch, job_id),
            )
            conn.commit()

    def mark_completed(
        self,
        job_id: str,
        *,
        score: Optional[float],
        summary_comment: Optional[str],
        mistakes: list[MistakeItem],
        timeline: list[TimelinePoint],
        artifacts: ArtifactsInfo,
    ) -> JobResponse:
        now_iso = utc_now_iso()
        now_epoch = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE jobs
                SET status = ?, stage = ?, progress = 100,
                    score = ?, summary_comment = ?,
                    mistakes_json = ?, timeline_json = ?,
                    artifacts_json = ?, error_json = NULL,
                    completed_at = ?, updated_at_epoch = ?
                WHERE job_id = ?
                """,
                (
                    JobStatus.COMPLETED.value,
                    JobStage.COMPLETED.value,
                    score,
                    summary_comment,
                    json.dumps([m.model_dump(mode="json") for m in mistakes]),
                    json.dumps([t.model_dump(mode="json") for t in timeline]),
                    json.dumps(artifacts.model_dump(mode="json")),
                    now_iso,
                    now_epoch,
                    job_id,
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            return self._row_to_stored_job(row).response

    def mark_failed(self, job_id: str, error: ErrorBody) -> None:
        now_iso = utc_now_iso()
        now_epoch = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE jobs
                SET status = ?, stage = ?, error_json = ?, completed_at = ?, updated_at_epoch = ?
                WHERE job_id = ?
                """,
                (
                    JobStatus.FAILED.value,
                    JobStage.FAILED.value,
                    json.dumps(error.model_dump(mode="json")),
                    now_iso,
                    now_epoch,
                    job_id,
                ),
            )
            conn.commit()

    def job_artifact_dir(self, job_id: str) -> Path:
        path = self._artifacts_dir / job_id
        path.mkdir(parents=True, exist_ok=True)
        return path

    def cleanup_expired(self) -> int:
        if self._retention_seconds <= 0:
            return 0
        cutoff = time.time() - self._retention_seconds
        removed = 0
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT job_id FROM jobs
                WHERE status IN (?, ?) AND updated_at_epoch < ?
                """,
                (JobStatus.COMPLETED.value, JobStatus.FAILED.value, cutoff),
            ).fetchall()
            for row in rows:
                jid = row["job_id"]
                art_dir = self._artifacts_dir / jid
                if art_dir.exists():
                    shutil.rmtree(art_dir, ignore_errors=True)
                conn.execute("DELETE FROM jobs WHERE job_id = ?", (jid,))
                removed += 1
            conn.commit()
        return removed

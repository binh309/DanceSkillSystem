from __future__ import annotations

import logging
import queue
import threading
from typing import Optional

from app.adapters.base import PipelineRunner
from app.core.errors import ServiceError
from app.models.schemas import ErrorBody, ErrorCode, JobStage
from app.storage.job_store import JobStore

logger = logging.getLogger("ai_service.queue")


class SingleWorkerQueue:
    """In-process single-concurrency worker queue (D-010: GPU concurrency = 1)."""

    def __init__(self, store: JobStore, runner: PipelineRunner) -> None:
        self._store = store
        self._runner = runner
        self._queue: queue.Queue[Optional[str]] = queue.Queue()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._worker_loop,
            name="ai-service-worker-1",
            daemon=True,
        )
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop_event.set()
        self._queue.put(None)
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None

    def enqueue(self, job_id: str) -> None:
        self._queue.put(job_id)

    def _worker_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                job_id = self._queue.get(timeout=0.25)
            except queue.Empty:
                continue
            if job_id is None:
                self._queue.task_done()
                break
            try:
                self._execute(job_id)
            finally:
                self._queue.task_done()

    def _execute(self, job_id: str) -> None:
        stored = self._store.get_job(job_id)
        if stored is None:
            return

        post_id = stored.request.sanitized_metadata().get("postId", stored.request.subjectId)
        logger.info("job_start jobId=%s postId=%s stage=queued", job_id, post_id)
        self._store.mark_started(job_id)
        started_job = self._store.get_job(job_id)
        started_at = (
            started_job.response.startedAt
            if started_job and started_job.response.startedAt
            else stored.response.createdAt
        )
        last_stage = JobStage.QUEUED

        def on_progress(stage: JobStage, progress: int) -> None:
            nonlocal last_stage
            last_stage = stage
            logger.info(
                "job_progress jobId=%s postId=%s stage=%s progress=%d",
                job_id,
                post_id,
                stage.value,
                progress,
            )
            self._store.update_progress(job_id, stage, progress)

        try:
            artifact_dir = self._store.job_artifact_dir(job_id)
            result = self._runner.run_job(
                job_id=job_id,
                request=stored.request,
                artifact_dir=artifact_dir,
                created_at=stored.response.createdAt,
                started_at=started_at,
                on_progress=on_progress,
            )
            self._store.mark_completed(
                job_id,
                score=result.score,
                summary_comment=result.summary_comment,
                mistakes=result.mistakes,
                timeline=result.timeline,
                artifacts=result.artifacts,
            )
            logger.info(
                "job_completed jobId=%s postId=%s stage=completed score=%s",
                job_id,
                post_id,
                result.score,
            )
        except ServiceError as exc:
            logger.warning(
                "job_failed jobId=%s postId=%s stage=%s code=%s",
                job_id,
                post_id,
                exc.body.stage,
                exc.body.code.value,
            )
            self._store.mark_failed(job_id, exc.body)
        except Exception as exc:  # pragma: no cover - defensive fallback
            logger.exception("job_unexpected_error jobId=%s postId=%s", job_id, post_id)
            self._store.mark_failed(
                job_id,
                ErrorBody(
                    code=ErrorCode.INTERNAL_ERROR,
                    message=f"Unexpected pipeline failure: {type(exc).__name__}",
                    stage=last_stage.value,
                    retryable=True,
                ),
            )
        finally:
            self._store.cleanup_expired()

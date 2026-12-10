from __future__ import annotations

from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import FileResponse, JSONResponse

from app.config import SERVICE_VERSION
from app.core.auth import require_api_key
from app.core.errors import ServiceError
from app.models.schemas import (
    CreateJobRequest,
    CreateJobResponse,
    ErrorCode,
    HealthResponse,
    JobResponse,
    JobStatus,
)

router = APIRouter(prefix="/v1")


@router.get("/health", response_model=HealthResponse)
def get_health(request: Request) -> JSONResponse:
    """Unauthenticated health probe per API_CONTRACT.md §3."""
    store = request.app.state.store
    runner = request.app.state.runner
    queued, running = store.count_active()
    ready, _reason = runner.is_ready()

    payload = HealthResponse(
        status="ok" if ready else "degraded",
        mode=runner.mode,
        gpuAvailable=runner.gpu_available,
        queuedJobs=queued,
        runningJobs=running,
        version=SERVICE_VERSION,
    ).model_dump(mode="json")

    status_code = 200 if ready else 503
    return JSONResponse(status_code=status_code, content=payload)


@router.post(
    "/jobs",
    status_code=202,
    response_model=CreateJobResponse,
    dependencies=[Depends(require_api_key)],
)
def create_job(
    body: CreateJobRequest,
    request: Request,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
) -> CreateJobResponse:
    settings = request.app.state.settings
    store = request.app.state.store
    runner = request.app.state.runner
    worker_queue = request.app.state.worker_queue

    ready, reason = runner.is_ready()
    if not ready:
        raise ServiceError(
            status_code=503,
            code=ErrorCode.SERVICE_UNAVAILABLE,
            message=reason or "AI service is currently degraded and cannot accept jobs.",
            stage="queued",
            retryable=True,
        )

    cleaned_key: Optional[str] = None
    if idempotency_key is not None:
        cleaned_key = idempotency_key.strip()
        if not cleaned_key:
            raise ServiceError(
                status_code=400,
                code=ErrorCode.INVALID_REQUEST,
                message="Idempotency-Key header must not be blank when provided.",
                stage="validating",
                retryable=False,
            )

    stored, created = store.create_or_get_job(
        body,
        idempotency_key=cleaned_key,
        max_queue_size=settings.max_queue_size,
    )
    if created:
        worker_queue.enqueue(stored.job_id)

    return CreateJobResponse(
        jobId=stored.job_id,
        status=stored.response.status,
        statusUrl=settings.build_public_path(f"/v1/jobs/{stored.job_id}"),
        createdAt=stored.response.createdAt,
    )


@router.get(
    "/jobs/{job_id}",
    response_model=JobResponse,
    dependencies=[Depends(require_api_key)],
)
def get_job(job_id: str, request: Request) -> JobResponse:
    store = request.app.state.store
    stored = store.get_job(job_id)
    if stored is None:
        raise ServiceError(
            status_code=404,
            code=ErrorCode.JOB_NOT_FOUND,
            message=f"Job '{job_id}' was not found or has expired.",
            stage="validating",
            retryable=False,
        )
    return stored.response


def _resolve_artifact_file(request: Request, job_id: str, filename: str) -> Path:
    store = request.app.state.store
    stored = store.get_job(job_id)
    if stored is None or stored.response.status != JobStatus.COMPLETED:
        raise ServiceError(
            status_code=404,
            code=ErrorCode.JOB_NOT_FOUND,
            message=f"Artifact '{filename}' is not available for job '{job_id}'.",
            stage="reporting",
            retryable=False,
        )
    path = store.job_artifact_dir(job_id) / filename
    if not path.is_file():
        raise ServiceError(
            status_code=404,
            code=ErrorCode.JOB_NOT_FOUND,
            message=f"Artifact '{filename}' was not generated for job '{job_id}'.",
            stage="reporting",
            retryable=False,
        )
    return path


@router.get(
    "/artifacts/{job_id}/pose3d.json",
    dependencies=[Depends(require_api_key)],
)
def get_pose3d_artifact(job_id: str, request: Request) -> FileResponse:
    path = _resolve_artifact_file(request, job_id, "pose3d.json")
    return FileResponse(path=str(path), media_type="application/json", filename="pose3d.json")


@router.get(
    "/artifacts/{job_id}/report.html",
    dependencies=[Depends(require_api_key)],
)
def get_report_html_artifact(job_id: str, request: Request) -> FileResponse:
    path = _resolve_artifact_file(request, job_id, "report.html")
    return FileResponse(
        path=str(path),
        media_type="text/html; charset=utf-8",
        filename="report.html",
    )


@router.get(
    "/artifacts/{job_id}/report.zip",
    dependencies=[Depends(require_api_key)],
)
def get_report_zip_artifact(job_id: str, request: Request) -> FileResponse:
    path = _resolve_artifact_file(request, job_id, "report.zip")
    return FileResponse(path=str(path), media_type="application/zip", filename="report.zip")

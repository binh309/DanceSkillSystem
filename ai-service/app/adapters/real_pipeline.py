from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Optional

from app.adapters.base import PipelineResult, PipelineRunner, ProgressCallback
from app.config import Settings
from app.core.errors import ServiceError
from app.models.schemas import CreateJobRequest, ErrorCode, JobStage


def _detect_cuda() -> bool:
    if importlib.util.find_spec("torch") is None:
        return False
    try:
        import torch  # type: ignore

        return bool(torch.cuda.is_available())
    except Exception:
        return False


class RealPipelineRunner(PipelineRunner):
    """
    Adapter shell for AI_MODE=real (populated in A5-A9 after Spike A1).

    Safely reports status='degraded' (HTTP 503) when real-mode GPU dependencies
    or checkpoints are not present on the current host.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._gpu_available = _detect_cuda()

    @property
    def mode(self) -> str:
        return "real"

    @property
    def gpu_available(self) -> bool:
        return self._gpu_available

    def is_ready(self) -> tuple[bool, Optional[str]]:
        missing: list[str] = []
        for pkg in ("torch", "ultralytics", "cv2"):
            if importlib.util.find_spec(pkg) is None:
                missing.append(pkg)
        if missing:
            return False, f"Missing real-mode dependencies: {', '.join(missing)}"
        if not self._settings.tcpformer_checkpoint or not Path(self._settings.tcpformer_checkpoint).is_file():
            return False, "TCPFORMER_CHECKPOINT is not configured or file does not exist (complete Spike A1)."
        return True, None

    def run_job(
        self,
        *,
        job_id: str,
        request: CreateJobRequest,
        artifact_dir: Path,
        created_at: str,
        started_at: str,
        on_progress: ProgressCallback,
    ) -> PipelineResult:
        ready, reason = self.is_ready()
        if not ready:
            raise ServiceError(
                status_code=503,
                code=ErrorCode.SERVICE_UNAVAILABLE,
                message=reason or "Real AI pipeline dependencies are unavailable.",
                stage=JobStage.QUEUED.value,
                retryable=True,
            )
        raise ServiceError(
            status_code=503,
            code=ErrorCode.SERVICE_UNAVAILABLE,
            message="Real AI pipeline adapters (A5-A9) are not yet enabled. Use AI_MODE=mock for integration.",
            stage=JobStage.POSE2D.value,
            retryable=True,
        )

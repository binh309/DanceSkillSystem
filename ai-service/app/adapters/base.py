from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from app.models.schemas import (
    ArtifactsInfo,
    CreateJobRequest,
    JobStage,
    MistakeItem,
    Pose3DArtifact,
    TimelinePoint,
)

ProgressCallback = Callable[[JobStage, int], None]


@dataclass
class PipelineResult:
    score: Optional[float]
    summary_comment: Optional[str]
    mistakes: list[MistakeItem]
    timeline: list[TimelinePoint]
    pose3d: Pose3DArtifact
    artifacts: ArtifactsInfo


class PipelineRunner(ABC):
    """Unified execution interface implemented by MockPipeline and RealPipeline."""

    @property
    @abstractmethod
    def mode(self) -> str:
        ...

    @property
    @abstractmethod
    def gpu_available(self) -> bool:
        ...

    @abstractmethod
    def is_ready(self) -> tuple[bool, Optional[str]]:
        """Return (ready, reason_if_degraded)."""
        ...

    @abstractmethod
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
        ...

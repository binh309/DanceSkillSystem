from __future__ import annotations

import hashlib
import time
from pathlib import Path
from typing import Optional

from app.adapters.base import PipelineResult, PipelineRunner, ProgressCallback
from app.adapters.canonical_pose import (
    arrays_to_pose3d_artifact,
    synthesize_standing_motion_h36m,
)
from app.adapters.report_renderer import write_job_artifacts
from app.config import Settings
from app.core.errors import ServiceError
from app.models.schemas import (
    ArtifactsInfo,
    CreateJobRequest,
    DeviationUnit,
    ErrorCode,
    InputMode,
    JobResponse,
    JobStage,
    JobStatus,
    JobType,
    MistakeItem,
    ModelInfo,
    PoseType,
    Severity,
    SourceView,
    TimelinePoint,
    utc_now_iso,
)


def _deterministic_seed(request: CreateJobRequest) -> int:
    key = "|".join(
        [
            request.jobType.value,
            request.inputMode.value,
            request.subjectId,
            request.videos.leftUrl or "",
            request.videos.rightUrl or "",
            request.referencePoseUrl or "",
        ]
    )
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    return int(digest[:8], 16)


def _check_mock_failure_trigger(request: CreateJobRequest) -> Optional[tuple[JobStage, ServiceError]]:
    """
    Deterministic mock failure triggers for backend/frontend integration testing (C12, C21).
    Triggered when subjectId or any input URL contains one of these marker tokens.
    """
    haystack = " ".join(
        filter(
            None,
            [
                request.subjectId,
                request.videos.leftUrl,
                request.videos.rightUrl,
                request.referencePoseUrl,
            ],
        )
    ).lower()

    if "fail-download" in haystack:
        return (
            JobStage.DOWNLOADING,
            ServiceError(
                status_code=500,
                code=ErrorCode.VIDEO_DOWNLOAD_FAILED,
                message="Mock trigger: failed to download input video URL.",
                stage=JobStage.DOWNLOADING.value,
                retryable=True,
            ),
        )
    if "fail-invalid-video" in haystack:
        return (
            JobStage.VALIDATING,
            ServiceError(
                status_code=422,
                code=ErrorCode.INVALID_VIDEO,
                message="Mock trigger: video container or duration is invalid.",
                stage=JobStage.VALIDATING.value,
                retryable=False,
            ),
        )
    if "fail-no-person" in haystack:
        return (
            JobStage.POSE2D,
            ServiceError(
                status_code=422,
                code=ErrorCode.NO_PERSON_DETECTED,
                message="No person was detected in the submitted video.",
                stage=JobStage.POSE2D.value,
                retryable=False,
            ),
        )
    if "fail-ref-invalid" in haystack:
        return (
            JobStage.ALIGNMENT,
            ServiceError(
                status_code=400,
                code=ErrorCode.REFERENCE_POSE_INVALID,
                message="Mock trigger: reference pose JSON is incompatible or invalid.",
                stage=JobStage.ALIGNMENT.value,
                retryable=False,
            ),
        )
    return None


class MockPipelineRunner(PipelineRunner):
    """Deterministic CPU-only pipeline for AI_MODE=mock (A4 / D-011)."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    @property
    def mode(self) -> str:
        return "mock"

    @property
    def gpu_available(self) -> bool:
        return False

    def is_ready(self) -> tuple[bool, Optional[str]]:
        return True, None

    def _sleep_step(self) -> None:
        delay_ms = self._settings.mock_step_delay_ms
        if delay_ms > 0:
            time.sleep(delay_ms / 1000.0)

    def _resolve_source_view(self, request: CreateJobRequest) -> SourceView:
        has_left = request.videos.leftUrl is not None
        has_right = request.videos.rightUrl is not None
        if request.inputMode == InputMode.MULTIVIEW or (has_left and has_right):
            return SourceView.FUSED
        if has_left:
            return SourceView.LEFT
        if has_right:
            return SourceView.RIGHT
        return SourceView.UNKNOWN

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
        failure = _check_mock_failure_trigger(request)

        def step(stage: JobStage, progress: int) -> None:
            on_progress(stage, progress)
            self._sleep_step()
            if failure is not None and failure[0] == stage:
                raise failure[1]

        step(JobStage.DOWNLOADING, 10)
        step(JobStage.VALIDATING, 20)
        step(JobStage.POSE2D, 40)
        step(JobStage.POSE3D, 60)

        seed = _deterministic_seed(request)
        fps = float(request.options.targetFps)
        duration_sec = 10.0
        num_frames = int(round(duration_sec * fps))
        source_view = self._resolve_source_view(request)

        coords, confs = synthesize_standing_motion_h36m(
            num_frames=num_frames,
            fps=fps,
            phase_offset=(seed % 100) / 100.0,
            left_elbow_bias_rad=0.28 if request.jobType == JobType.GRADING else 0.0,
        )
        pose3d = arrays_to_pose3d_artifact(
            coords_3d=coords,
            confidences=confs,
            fps=fps,
            pose_type=PoseType.POSE_3D,
            source_view=source_view,
            model_info=ModelInfo(
                pose2d="mock-pose2d:0.1.0",
                pose3d="mock-pose3d:0.1.0",
            ),
            facing_canonicalized=False,
        )

        score: Optional[float] = None
        summary_comment: Optional[str] = None
        mistakes: list[MistakeItem] = []
        timeline: list[TimelinePoint] = []

        if request.jobType == JobType.GRADING:
            step(JobStage.ALIGNMENT, 75)
            step(JobStage.SCORING, 88)

            # Deterministic score in [76.0, 94.0] derived from request payload.
            score = round(76.0 + ((seed % 181) / 10.0), 1)
            deviation = round(14.0 + ((seed % 140) / 10.0), 1)
            severity = (
                Severity.HIGH
                if deviation >= 35.0
                else Severity.MEDIUM
                if deviation >= 20.0
                else Severity.LOW
            )

            mistakes = [
                MistakeItem(
                    code="JOINT_ANGLE_DEVIATION",
                    joint="left_elbow",
                    startMs=3200,
                    endMs=4100,
                    severity=severity,
                    deviation=deviation,
                    unit=DeviationUnit.DEG,
                    refTimeMs=3400,
                    message=f"Khuỷu tay trái lệch khoảng {deviation:.1f} độ.",
                ),
                MistakeItem(
                    code="POSTURE_ALIGNMENT_ERROR",
                    joint="right_knee",
                    startMs=6500,
                    endMs=7400,
                    severity=Severity.LOW,
                    deviation=11.4,
                    unit=DeviationUnit.DEG,
                    refTimeMs=6650,
                    message="Đầu gối phải lệch nhẹ 11.4 độ so với bài mẫu.",
                ),
            ]
            summary_comment = (
                f"Điểm: {score:.1f}/100. Cần cải thiện khuỷu tay trái ở giây 3.2–4.1 "
                f"(lệch {deviation:.1f} độ)."
            )

            sample_count = int(duration_sec * 2) + 1  # every 500ms
            for i in range(sample_count):
                t_ms = i * 500
                dip = 12.0 if 3000 <= t_ms <= 4500 else (5.0 if 6500 <= t_ms <= 7500 else 0.0)
                wave = ((i * 7 + seed) % 9 - 4) * 0.6
                pt_score = round(max(0.0, min(100.0, score + 4.0 - dip + wave)), 1)
                worst = (
                    "left_elbow"
                    if 3000 <= t_ms <= 4500
                    else ("right_knee" if 6500 <= t_ms <= 7500 else None)
                )
                timeline.append(
                    TimelinePoint(
                        timeMs=t_ms,
                        score=pt_score,
                        worstJoint=worst,
                        refTimeMs=min(int(duration_sec * 1000), t_ms + 120),
                    )
                )

        step(JobStage.REPORTING, 95)

        generate_report = request.options.generateReport
        artifacts = ArtifactsInfo(
            pose3dUrl=self._settings.build_public_path(f"/v1/artifacts/{job_id}/pose3d.json"),
            reportHtmlUrl=(
                self._settings.build_public_path(f"/v1/artifacts/{job_id}/report.html")
                if generate_report
                else None
            ),
            reportZipUrl=(
                self._settings.build_public_path(f"/v1/artifacts/{job_id}/report.zip")
                if generate_report
                else None
            ),
        )

        completed_snapshot = JobResponse(
            jobId=job_id,
            jobType=request.jobType,
            status=JobStatus.COMPLETED,
            stage=JobStage.COMPLETED,
            progress=100,
            score=score,
            summaryComment=summary_comment,
            mistakes=mistakes,
            timeline=timeline,
            artifacts=artifacts,
            error=None,
            createdAt=created_at,
            startedAt=started_at,
            completedAt=utc_now_iso(),
        )
        write_job_artifacts(
            artifact_dir=artifact_dir,
            job=completed_snapshot,
            metadata=request.sanitized_metadata(),
            pose3d=pose3d,
            scoring_config=self._settings.scoring.to_dict(request.options.targetFps),
            generate_report=generate_report,
        )

        return PipelineResult(
            score=score,
            summary_comment=summary_comment,
            mistakes=mistakes,
            timeline=timeline,
            pose3d=pose3d,
            artifacts=artifacts,
        )

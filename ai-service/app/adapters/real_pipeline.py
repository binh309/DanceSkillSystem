from __future__ import annotations

import importlib.util
import tempfile
from pathlib import Path
from typing import Optional

from app.adapters.base import PipelineResult, PipelineRunner, ProgressCallback
from app.adapters.canonical_pose import arrays_to_pose3d_artifact
from app.adapters.pose2d import Pose2DAdapter, YoloPose2DAdapter
from app.adapters.pose3d import (
    Fallback2DPose3DAdapter,
    Pose3DAdapter,
    TCPFormerPose3DAdapter,
)
from app.adapters.report_renderer import write_job_artifacts
from app.adapters.scoring import grade_poses
from app.adapters.video_io import (
    download_reference_pose,
    download_video_streamed,
    sample_video_frames,
)
from app.config import Settings
from app.core.device import select_device
from app.core.errors import ServiceError
from app.models.schemas import (
    ArtifactsInfo,
    CreateJobRequest,
    ErrorCode,
    InputMode,
    JobResponse,
    JobStage,
    JobStatus,
    JobType,
    MistakeItem,
    ModelInfo,
    Pose3DArtifact,
    PoseViewData,
    SourceView,
    TimelinePoint,
    utc_now_iso,
)


class RealPipelineRunner(PipelineRunner):
    """
    Production compute pipeline (A5-A9) using replaceable Pose2D, Pose3D,
    DTW scoring, and self-contained report adapters (D-008).

    Supports automatic CUDA/CPU selection and runs identically on Colab (dev/test)
    and on a local GPU PC (final deployment) without hardcoded paths.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        pose2d_adapter: Optional[Pose2DAdapter] = None,
        pose3d_adapter: Optional[Pose3DAdapter] = None,
    ) -> None:
        self._settings = settings
        self._device_info = select_device(settings.ai_device)
        self._custom_adapters = pose2d_adapter is not None or pose3d_adapter is not None
        self._pose2d: Pose2DAdapter = pose2d_adapter or YoloPose2DAdapter(
            model_name=settings.pose2d_model,
            requested_device=settings.ai_device,
        )
        self._pose3d: Pose3DAdapter = pose3d_adapter or self._build_pose3d_adapter(settings)

    @staticmethod
    def _build_pose3d_adapter(settings: Settings) -> Pose3DAdapter:
        backend = settings.pose3d_backend
        if backend == "fallback_2d":
            return Fallback2DPose3DAdapter()
        return TCPFormerPose3DAdapter(
            repo_dir=settings.tcpformer_repo_dir,
            checkpoint_path=settings.tcpformer_checkpoint,
            config_path=settings.tcpformer_config,
            clip_len=settings.tcpformer_clip_len,
            requested_device=settings.ai_device,
        )

    @property
    def mode(self) -> str:
        return "real"

    @property
    def gpu_available(self) -> bool:
        return self._device_info.cuda_available

    def is_ready(self) -> tuple[bool, Optional[str]]:
        if self._custom_adapters:
            return True, None

        missing = [
            pkg
            for pkg in ("torch", "ultralytics", "cv2")
            if importlib.util.find_spec(pkg) is None
        ]
        if missing:
            return False, f"Missing real-mode dependencies: {', '.join(missing)}"

        if isinstance(self._pose3d, TCPFormerPose3DAdapter):
            ok, reason = self._pose3d.is_available()
            if not ok:
                return False, reason

        return True, None

    def _select_video_urls(self, request: CreateJobRequest) -> list[tuple[SourceView, str]]:
        urls: list[tuple[SourceView, str]] = []
        if request.videos.leftUrl is not None:
            urls.append((SourceView.LEFT, request.videos.leftUrl))
        if request.videos.rightUrl is not None:
            urls.append((SourceView.RIGHT, request.videos.rightUrl))
        if request.inputMode == InputMode.MONOCULAR and len(urls) > 1:
            # P0 monocular grades one primary view; P1 multiview processes both independently.
            return [urls[0]]
        return urls

    def _extract_single_view(
        self,
        *,
        video_path: Path,
        source_view: SourceView,
        target_fps: int,
        on_stage: Optional[ProgressCallback] = None,
    ) -> Pose3DArtifact:
        if on_stage:
            on_stage(JobStage.VALIDATING, 22)
        sampled = sample_video_frames(
            video_path,
            target_fps=target_fps,
            min_duration_sec=self._settings.min_video_duration_sec,
            max_duration_sec=self._settings.max_video_duration_sec,
        )
        if on_stage:
            on_stage(JobStage.POSE2D, 45)
        pose2d = self._pose2d.extract(sampled.frames, sampled.width, sampled.height)

        if on_stage:
            on_stage(JobStage.POSE3D, 65)
        pose3d_res = self._pose3d.lift(
            pose2d.h36m_2d,
            pose2d.h36m_conf,
            sampled.width,
            sampled.height,
        )
        return arrays_to_pose3d_artifact(
            coords_3d=pose3d_res.coords_3d,
            confidences=pose2d.h36m_conf,
            fps=sampled.effective_fps,
            pose_type=pose3d_res.pose_type,
            source_view=source_view,
            model_info=ModelInfo(pose2d=pose2d.model_id, pose3d=pose3d_res.model_id),
            facing_canonicalized=False,
        )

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

        selected_videos = self._select_video_urls(request)
        if not selected_videos:
            raise ServiceError(
                status_code=400,
                code=ErrorCode.INVALID_REQUEST,
                message="No input video URL provided.",
                stage=JobStage.VALIDATING.value,
                retryable=False,
            )

        with tempfile.TemporaryDirectory(prefix=f"ai_job_{job_id}_") as tmp_dir_str:
            tmp_dir = Path(tmp_dir_str)
            on_progress(JobStage.DOWNLOADING, 10)

            local_videos: list[tuple[SourceView, Path]] = []
            for idx, (view, url) in enumerate(selected_videos):
                dest = tmp_dir / f"input_{view.value}_{idx}.bin"
                download_video_streamed(
                    url,
                    dest,
                    max_size_mb=self._settings.max_video_size_mb,
                    timeout_sec=self._settings.download_timeout_sec,
                )
                local_videos.append((view, dest))

            reference_pose: Optional[Pose3DArtifact] = None
            if request.jobType == JobType.GRADING:
                assert request.referencePoseUrl is not None
                reference_pose = download_reference_pose(
                    request.referencePoseUrl,
                    timeout_sec=self._settings.download_timeout_sec,
                )

            per_view_poses: list[Pose3DArtifact] = []
            for idx, (view, video_path) in enumerate(local_videos):
                cb = on_progress if idx == 0 else None
                per_view_poses.append(
                    self._extract_single_view(
                        video_path=video_path,
                        source_view=view,
                        target_fps=request.options.targetFps,
                        on_stage=cb,
                    )
                )

            primary_pose = per_view_poses[0]
            if len(per_view_poses) > 1:
                primary_pose = primary_pose.model_copy(
                    update={
                        "sourceView": SourceView.FUSED,
                        "views": [
                            PoseViewData(
                                sourceView=p.sourceView,
                                poseType=p.poseType,
                                fps=p.fps,
                                frames=p.frames,
                            )
                            for p in per_view_poses
                        ],
                    }
                )

            score: Optional[float] = None
            summary_comment: Optional[str] = None
            mistakes: list[MistakeItem] = []
            timeline: list[TimelinePoint] = []

            if request.jobType == JobType.GRADING:
                assert reference_pose is not None
                on_progress(JobStage.ALIGNMENT, 78)
                on_progress(JobStage.SCORING, 88)
                if len(per_view_poses) == 1:
                    graded = grade_poses(
                        student_pose=per_view_poses[0],
                        reference_pose=reference_pose,
                        scoring=self._settings.scoring,
                    )
                    score = graded.score
                    summary_comment = graded.summary_comment
                    mistakes = graded.mistakes
                    timeline = graded.timeline
                else:
                    # P1 independent two-view monocular grading & aggregation
                    view_grades = [
                        grade_poses(
                            student_pose=p,
                            reference_pose=reference_pose,
                            scoring=self._settings.scoring,
                        )
                        for p in per_view_poses
                    ]
                    score = round(sum(g.score for g in view_grades) / len(view_grades), 1)
                    primary_grade = min(view_grades, key=lambda g: g.score)
                    mistakes = primary_grade.mistakes
                    timeline = primary_grade.timeline
                    summary_comment = (
                        f"Điểm trung bình 2 góc nhìn: {score:.1f}/100. "
                        + primary_grade.summary_comment
                    )

            on_progress(JobStage.REPORTING, 95)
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
                pose3d=primary_pose,
                scoring_config=self._settings.scoring.to_dict(request.options.targetFps),
                generate_report=generate_report,
            )

            return PipelineResult(
                score=score,
                summary_comment=summary_comment,
                mistakes=mistakes,
                timeline=timeline,
                pose3d=primary_pose,
                artifacts=artifacts,
            )

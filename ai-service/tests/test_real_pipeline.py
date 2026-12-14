from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import numpy as np
import pytest

from app.adapters import real_pipeline as real_pipeline_mod
from app.adapters.canonical_pose import (
    arrays_to_pose3d_artifact,
    synthesize_standing_motion_h36m,
)
from app.adapters.pose2d import Pose2DAdapter, Pose2DResult
from app.adapters.pose3d import Pose3DAdapter, Pose3DResult
from app.adapters.real_pipeline import RealPipelineRunner
from app.adapters.video_io import SampledVideo
from app.config import Settings
from app.models.schemas import (
    CreateJobRequest,
    JobStage,
    ModelInfo,
    Pose3DArtifact,
    PoseType,
    SourceView,
    utc_now_iso,
)


class _StubPose2D(Pose2DAdapter):
    @property
    def model_id(self) -> str:
        return "stub-yolo:1.0"

    def extract(self, frames: list[np.ndarray], width: int, height: int) -> Pose2DResult:
        n = len(frames)
        return Pose2DResult(
            h36m_2d=np.zeros((n, 17, 2), dtype=np.float64),
            h36m_conf=np.full((n, 17), 0.95, dtype=np.float64),
            valid_frame_ratio=1.0,
            model_id=self.model_id,
        )


class _StubPose3D(Pose3DAdapter):
    def __init__(self, left_elbow_bias_rad: float = 0.0) -> None:
        self._bias = left_elbow_bias_rad

    @property
    def model_id(self) -> str:
        return "stub-tcpformer:81"

    def lift(
        self, h36m_2d: np.ndarray, h36m_conf: np.ndarray, width: int, height: int
    ) -> Pose3DResult:
        coords, _ = synthesize_standing_motion_h36m(
            num_frames=h36m_2d.shape[0],
            fps=15.0,
            left_elbow_bias_rad=self._bias,
        )
        return Pose3DResult(
            coords_3d=coords,
            pose_type=PoseType.POSE_3D,
            model_id=self.model_id,
        )


def test_real_pipeline_end_to_end_reference_and_grading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Patch network download and OpenCV decode so we test RealPipelineRunner orchestration
    # cleanly on CPU without external network or GPU weights.
    def fake_download_video(url: str, dest: Path, **_kwargs) -> Path:
        dest.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64)
        return dest

    def fake_sample(video_path: Path, *, target_fps: int = 15, **_kwargs) -> SampledVideo:
        dummy_frames = [np.zeros((48, 64, 3), dtype=np.uint8) for _ in range(75)]
        return SampledVideo(
            frames=dummy_frames,
            effective_fps=float(target_fps),
            source_fps=30.0,
            width=64,
            height=48,
            duration_sec=5.0,
        )

    monkeypatch.setattr(real_pipeline_mod, "download_video_streamed", fake_download_video)
    monkeypatch.setattr(real_pipeline_mod, "sample_video_frames", fake_sample)

    settings = Settings(ai_mode="real", api_key="k", storage_dir=tmp_path / "data")

    # 1) Teacher reference job
    ref_runner = RealPipelineRunner(
        settings,
        pose2d_adapter=_StubPose2D(),
        pose3d_adapter=_StubPose3D(left_elbow_bias_rad=0.0),
    )
    assert ref_runner.is_ready() == (True, None)

    ref_stages: list[JobStage] = []
    ref_req = CreateJobRequest.model_validate(
        {
            "jobType": "reference",
            "inputMode": "monocular",
            "subjectId": "teacher-1",
            "videos": {"leftUrl": "http://192.168.1.20:3000/teacher.mp4"},
            "metadata": {"exerciseTitle": "Bài mẫu 1"},
        }
    )
    ref_dir = tmp_path / "artifacts" / "job_ref"
    ref_res = ref_runner.run_job(
        job_id="job_ref",
        request=ref_req,
        artifact_dir=ref_dir,
        created_at=utc_now_iso(),
        started_at=utc_now_iso(),
        on_progress=lambda st, _p: ref_stages.append(st),
    )
    assert ref_res.score is None
    assert ref_res.summary_comment is None
    assert (ref_dir / "pose3d.json").is_file()
    assert (ref_dir / "report.zip").is_file()
    assert JobStage.POSE2D in ref_stages and JobStage.POSE3D in ref_stages

    saved_ref_pose = Pose3DArtifact.model_validate(
        json.loads((ref_dir / "pose3d.json").read_text(encoding="utf-8"))
    )
    monkeypatch.setattr(
        real_pipeline_mod, "download_reference_pose", lambda _url, **_kw: saved_ref_pose
    )

    # 2) Student grading job (multiview 2-video path -> verifies P1 independent aggregation too!)
    grade_runner = RealPipelineRunner(
        settings,
        pose2d_adapter=_StubPose2D(),
        pose3d_adapter=_StubPose3D(left_elbow_bias_rad=0.25),
    )
    grade_stages: list[JobStage] = []
    grade_req = CreateJobRequest.model_validate(
        {
            "jobType": "grading",
            "inputMode": "multiview",
            "subjectId": "student-1",
            "referencePoseUrl": "http://192.168.1.20:3000/ref.json",
            "videos": {
                "leftUrl": "http://192.168.1.20:3000/s_left.mp4",
                "rightUrl": "http://192.168.1.20:3000/s_right.mp4",
            },
            "metadata": {"exerciseTitle": "Bài nộp HV", "authorName": "Nguyễn A"},
        }
    )
    grade_dir = tmp_path / "artifacts" / "job_grade"
    grade_res = grade_runner.run_job(
        job_id="job_grade",
        request=grade_req,
        artifact_dir=grade_dir,
        created_at=utc_now_iso(),
        started_at=utc_now_iso(),
        on_progress=lambda st, _p: grade_stages.append(st),
    )

    assert grade_res.score is not None and 0.0 <= grade_res.score <= 100.0
    assert grade_res.summary_comment is not None
    assert grade_res.pose3d.sourceView == SourceView.FUSED
    assert grade_res.pose3d.views is not None and len(grade_res.pose3d.views) == 2
    assert JobStage.ALIGNMENT in grade_stages and JobStage.SCORING in grade_stages

    with zipfile.ZipFile(grade_dir / "report.zip") as zf:
        assert {"report.html", "result.json", "pose3d.json"}.issubset(set(zf.namelist()))
        result_json = json.loads(zf.read("result.json").decode("utf-8"))
        assert result_json["score"] == grade_res.score
        assert result_json["scoringConfig"]["version"] == "1.0"

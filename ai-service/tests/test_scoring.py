from __future__ import annotations

import numpy as np
import pytest

from app.adapters.canonical_pose import (
    arrays_to_pose3d_artifact,
    synthesize_standing_motion_h36m,
)
from app.adapters.pose2d import select_primary_person
from app.adapters.pose3d import (
    Fallback2DPose3DAdapter,
    build_sliding_windows,
    merge_sliding_windows,
    normalize_screen_coordinates,
)
from app.adapters.scoring import grade_poses
from app.config import ScoringDefaults
from app.core.errors import ServiceError
from app.models.schemas import ErrorCode, ModelInfo, PoseType, SourceView


def _make_pose_artifact(
    *,
    num_frames: int = 90,
    fps: float = 15.0,
    phase_offset: float = 0.0,
    left_elbow_bias_rad: float = 0.0,
    pose_type: PoseType = PoseType.POSE_3D,
    elbow_bend_window: tuple[int, int] | None = None,
) -> "Pose3DArtifact":
    coords, confs = synthesize_standing_motion_h36m(
        num_frames=num_frames,
        fps=fps,
        phase_offset=phase_offset,
        left_elbow_bias_rad=left_elbow_bias_rad,
    )
    if elbow_bend_window is not None:
        s, e = elbow_bend_window
        # Strongly bend left_wrist (index 13) back toward left_shoulder (index 11)
        # to create a clear, sustained >30 deg left_elbow angle deviation.
        coords[s:e, 13, 0] = coords[s:e, 12, 0] + 0.22
        coords[s:e, 13, 1] = coords[s:e, 12, 1] - 0.10
    return arrays_to_pose3d_artifact(
        coords_3d=coords,
        confidences=confs,
        fps=fps,
        pose_type=pose_type,
        source_view=SourceView.LEFT,
        model_info=ModelInfo(pose2d="unit-test", pose3d="unit-test"),
    )


def test_identical_motion_scores_100_with_no_mistakes() -> None:
    ref = _make_pose_artifact(num_frames=75, fps=15.0)
    stu = _make_pose_artifact(num_frames=75, fps=15.0)
    out = grade_poses(student_pose=stu, reference_pose=ref, scoring=ScoringDefaults())

    assert out.score == 100.0
    assert out.mistakes == []
    assert len(out.timeline) >= 10
    assert all(pt.worstJoint is None for pt in out.timeline)


def test_dtw_handles_tempo_difference_gracefully() -> None:
    # Same motion performed ~20% slower (90 frames vs 75 frames)
    ref = _make_pose_artifact(num_frames=75, fps=15.0)
    coords_ref, confs_ref = synthesize_standing_motion_h36m(num_frames=75, fps=15.0)
    # Resample coordinates smoothly to 90 frames (slower playback of exact same choreography)
    old_t = np.linspace(0.0, 1.0, 75)
    new_t = np.linspace(0.0, 1.0, 90)
    slow_coords = np.zeros((90, 17, 3), dtype=np.float64)
    for j in range(17):
        for d in range(3):
            slow_coords[:, j, d] = np.interp(new_t, old_t, coords_ref[:, j, d])
    slow_confs = np.full((90, 17), 0.96, dtype=np.float64)
    stu = arrays_to_pose3d_artifact(
        coords_3d=slow_coords,
        confidences=slow_confs,
        fps=15.0,
        pose_type=PoseType.POSE_3D,
        source_view=SourceView.LEFT,
        model_info=ModelInfo(pose2d="unit-test", pose3d="unit-test"),
    )

    out = grade_poses(student_pose=stu, reference_pose=ref, scoring=ScoringDefaults())
    assert out.score >= 95.0
    assert out.mistakes == []


def test_detects_sustained_left_elbow_mistake_with_contract_fields() -> None:
    ref = _make_pose_artifact(num_frames=90, fps=15.0)
    stu = _make_pose_artifact(num_frames=90, fps=15.0, elbow_bend_window=(30, 52))

    out = grade_poses(student_pose=stu, reference_pose=ref, scoring=ScoringDefaults())
    assert 40.0 <= out.score < 98.0
    assert len(out.mistakes) >= 1
    elbow_mistakes = [m for m in out.mistakes if m.joint == "left_elbow"]
    assert len(elbow_mistakes) >= 1
    m0 = elbow_mistakes[0]
    assert m0.code == "JOINT_ANGLE_DEVIATION"
    assert m0.unit.value == "deg"
    assert m0.deviation >= 20.0
    assert m0.severity.value in {"medium", "high"}
    assert 1800 <= m0.startMs <= 2200
    assert m0.endMs > m0.startMs
    assert "Điểm:" in out.summary_comment


def test_pose_type_mismatch_raises_reference_pose_invalid() -> None:
    ref_3d = _make_pose_artifact(pose_type=PoseType.POSE_3D)
    stu_2d = _make_pose_artifact(pose_type=PoseType.FALLBACK_2D)

    with pytest.raises(ServiceError) as exc:
        grade_poses(student_pose=stu_2d, reference_pose=ref_3d, scoring=ScoringDefaults())
    assert exc.value.body.code == ErrorCode.REFERENCE_POSE_INVALID


def test_sliding_window_roundtrip_and_fallback_2d_adapter() -> None:
    # Short clip (< 81 frames) and long clip (> 81 frames) round-trip accurately
    for total in (30, 81, 175):
        seq = np.random.default_rng(42).normal(size=(total, 17, 3))
        wins, starts, n = build_sliding_windows(seq, clip_len=81)
        merged = merge_sliding_windows(wins, starts, n)
        assert merged.shape == (total, 17, 3)
        assert np.allclose(merged, seq, atol=1e-6)

    # Fallback2DPose3DAdapter produces valid Y-up right-handed coordinates with z=0
    h36m_2d = np.full((12, 17, 2), [320.0, 240.0], dtype=np.float64)
    h36m_conf = np.full((12, 17), 0.9, dtype=np.float64)
    norm_2d = normalize_screen_coordinates(h36m_2d, 640, 480)
    assert np.allclose(norm_2d, 0.0, atol=1e-6)

    adapter = Fallback2DPose3DAdapter()
    res = adapter.lift(h36m_2d, h36m_conf, 640, 480)
    assert res.pose_type == PoseType.FALLBACK_2D
    assert res.coords_3d.shape == (12, 17, 3)
    assert np.allclose(res.coords_3d[:, :, 2], 0.0)


def test_select_primary_person_prefers_dominant_tracked_subject() -> None:
    # Person 0: small background person; Person 1: large foreground dancer near previous center
    xy = np.zeros((2, 17, 2), dtype=np.float64)
    conf = np.array([[0.75] * 17, [0.92] * 17], dtype=np.float64)
    boxes = np.array([[10, 10, 60, 110], [200, 80, 440, 450]], dtype=np.float64)
    prev_center = np.array([315.0, 260.0], dtype=np.float64)

    idx, center = select_primary_person(xy, conf, boxes, prev_center, frame_diag=800.0)
    assert idx == 1
    assert np.allclose(center, [320.0, 265.0])

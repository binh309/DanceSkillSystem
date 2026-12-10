from __future__ import annotations

import numpy as np
import pytest

from app.adapters.canonical_pose import (
    H36M_17_BONES,
    arrays_to_pose3d_artifact,
    coco17_to_h36m17,
    normalize_h36m_sequence,
)
from app.models.schemas import H36M_17_JOINTS, ModelInfo, PoseType, SourceView


def _make_coco_fixture(num_frames: int = 20) -> tuple[np.ndarray, np.ndarray]:
    xy = np.zeros((num_frames, 17, 2), dtype=np.float64)
    conf = np.full((num_frames, 17), 0.92, dtype=np.float64)
    xy[:, 0] = [100.0, 20.0]   # nose
    xy[:, 1] = [96.0, 14.0]    # left_eye
    xy[:, 2] = [104.0, 14.0]   # right_eye
    xy[:, 3] = [90.0, 18.0]    # left_ear
    xy[:, 4] = [110.0, 18.0]   # right_ear
    xy[:, 5] = [75.0, 45.0]    # left_shoulder
    xy[:, 6] = [125.0, 45.0]   # right_shoulder
    xy[:, 7] = [55.0, 75.0]    # left_elbow
    xy[:, 8] = [145.0, 75.0]   # right_elbow
    xy[:, 9] = [40.0, 105.0]   # left_wrist
    xy[:, 10] = [160.0, 105.0] # right_wrist
    xy[:, 11] = [85.0, 120.0]  # left_hip
    xy[:, 12] = [115.0, 120.0] # right_hip
    xy[:, 13] = [83.0, 175.0]  # left_knee
    xy[:, 14] = [117.0, 175.0] # right_knee
    xy[:, 15] = [83.0, 230.0]  # left_ankle
    xy[:, 16] = [117.0, 230.0] # right_ankle
    return xy, conf


def test_coco17_to_h36m17_geometry_and_order() -> None:
    coco_xy, coco_conf = _make_coco_fixture(num_frames=10)
    h36m, h36m_conf = coco17_to_h36m17(coco_xy, coco_conf)

    assert h36m.shape == (10, 17, 2)
    assert h36m_conf.shape == (10, 17)
    # Pelvis = midpoint of hips (85,120) and (115,120) -> (100,120)
    assert np.allclose(h36m[:, 0], [100.0, 120.0])
    # Thorax = midpoint of shoulders (75,45) and (125,45) -> (100,45)
    assert np.allclose(h36m[:, 8], [100.0, 45.0])
    # Spine = midpoint of pelvis & thorax -> (100, 82.5)
    assert np.allclose(h36m[:, 7], [100.0, 82.5])
    # Right/left hip mapping
    assert np.allclose(h36m[:, 1], [115.0, 120.0])
    assert np.allclose(h36m[:, 4], [85.0, 120.0])
    # Head = eye midpoint (100, 14)
    assert np.allclose(h36m[:, 10], [100.0, 14.0])


def test_occlusion_interpolated_with_low_confidence() -> None:
    coco_xy, coco_conf = _make_coco_fixture(num_frames=10)
    # Linear motion on left_wrist (index 9) with occlusion in frames 4..6
    for i in range(10):
        coco_xy[i, 9] = [40.0 + i * 2.0, 105.0]
    coco_xy[4:7, 9] = np.nan
    coco_conf[4:7, 9] = 0.02

    h36m, h36m_conf = coco17_to_h36m17(coco_xy, coco_conf)
    # H36M index 13 is left_wrist
    assert np.all(np.isfinite(h36m[:, 13, :]))
    assert pytest.approx(h36m[5, 13, 0], abs=1e-4) == 50.0
    assert h36m_conf[5, 13] < 0.2


def test_normalize_and_artifact_schema() -> None:
    coco_xy, coco_conf = _make_coco_fixture(num_frames=15)
    h36m_2d, h36m_conf = coco17_to_h36m17(coco_xy, coco_conf)
    coords_3d = np.zeros((15, 17, 3), dtype=np.float64)
    coords_3d[:, :, 0] = h36m_2d[:, :, 0]
    coords_3d[:, :, 1] = -h36m_2d[:, :, 1]

    norm_3d, mean_bone = normalize_h36m_sequence(coords_3d)
    assert mean_bone > 0.0
    assert np.allclose(norm_3d[:, 0, :], 0.0)

    bone_lengths = [
        np.linalg.norm(norm_3d[:, b, :] - norm_3d[:, a, :], axis=-1)
        for a, b in H36M_17_BONES
    ]
    assert pytest.approx(float(np.mean(bone_lengths)), abs=1e-4) == 1.0

    artifact = arrays_to_pose3d_artifact(
        coords_3d=coords_3d,
        confidences=h36m_conf,
        fps=15.0,
        pose_type=PoseType.POSE_3D,
        source_view=SourceView.RIGHT,
        model_info=ModelInfo(pose2d="yolo-test", pose3d="tcpformer-test"),
    )
    assert artifact.schemaVersion == "1.0"
    assert artifact.skeleton == "h36m_17"
    assert artifact.durationMs == 1000
    assert tuple(j.name for j in artifact.frames[0].joints) == H36M_17_JOINTS
    assert artifact.frames[0].joints[0].x == 0.0
    assert artifact.frames[0].joints[0].y == 0.0
    assert artifact.frames[0].joints[0].z == 0.0

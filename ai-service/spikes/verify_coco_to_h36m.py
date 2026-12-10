"""
Spike A2 Verification Script — COCO-17 to H36M-17 Canonical Pose Conversion.

Run from ai-service/:
    python spikes/verify_coco_to_h36m.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.adapters.canonical_pose import (
    H36M_17_BONES,
    arrays_to_pose3d_artifact,
    coco17_to_h36m17,
    normalize_h36m_sequence,
)
from app.models.schemas import H36M_17_JOINTS, ModelInfo, PoseType, SourceView


def build_synthetic_coco17_clip(num_frames: int = 45, fps: float = 15.0) -> tuple[np.ndarray, np.ndarray]:
    """Build a standing waving person in image pixel space (640x480) with a simulated occlusion."""
    t = np.arange(num_frames, dtype=np.float64) / fps
    xy = np.zeros((num_frames, 17, 2), dtype=np.float64)
    conf = np.full((num_frames, 17), 0.95, dtype=np.float64)

    cx, cy = 320.0, 260.0  # pelvis center in pixels (y down in image coords)
    # Head / eyes / ears
    xy[:, 0] = [cx, cy - 125.0]          # nose
    xy[:, 1] = [cx - 8.0, cy - 135.0]    # left_eye
    xy[:, 2] = [cx + 8.0, cy - 135.0]    # right_eye
    xy[:, 3] = [cx - 16.0, cy - 128.0]   # left_ear
    xy[:, 4] = [cx + 16.0, cy - 128.0]   # right_ear
    # Shoulders
    xy[:, 5] = [cx - 38.0, cy - 95.0]    # left_shoulder
    xy[:, 6] = [cx + 38.0, cy - 95.0]    # right_shoulder
    # Elbows & wrists (arm wave)
    wave = 25.0 * np.sin(2.0 * np.pi * 0.5 * t)
    xy[:, 7, 0] = cx - 78.0
    xy[:, 7, 1] = cy - 60.0 - wave
    xy[:, 8, 0] = cx + 78.0
    xy[:, 8, 1] = cy - 60.0 - wave
    xy[:, 9, 0] = cx - 108.0
    xy[:, 9, 1] = cy - 30.0 - 1.5 * wave
    xy[:, 10, 0] = cx + 108.0
    xy[:, 10, 1] = cy - 30.0 - 1.5 * wave
    # Hips, knees, ankles
    xy[:, 11] = [cx - 24.0, cy]          # left_hip
    xy[:, 12] = [cx + 24.0, cy]          # right_hip
    xy[:, 13] = [cx - 26.0, cy + 82.0]   # left_knee
    xy[:, 14] = [cx + 26.0, cy + 82.0]   # right_knee
    xy[:, 15] = [cx - 26.0, cy + 162.0]  # left_ankle
    xy[:, 16] = [cx + 26.0, cy + 162.0]  # right_ankle

    # Simulate brief occlusion on left_wrist (index 9) for frames 15..19
    xy[15:20, 9] = np.nan
    conf[15:20, 9] = 0.05
    return xy, conf


def main() -> None:
    fps = 15.0
    coco_xy, coco_conf = build_synthetic_coco17_clip(num_frames=45, fps=fps)
    h36m_2d, h36m_conf = coco17_to_h36m17(coco_xy, coco_conf)

    # Convert pixel Y-down to right-handed Y-up and lift to synthetic 3D (z=0 baseline for A2 check)
    coords_3d = np.zeros((h36m_2d.shape[0], 17, 3), dtype=np.float64)
    coords_3d[:, :, 0] = h36m_2d[:, :, 0]
    coords_3d[:, :, 1] = -h36m_2d[:, :, 1]
    coords_3d[:, :, 2] = 0.0

    norm_3d, mean_bone = normalize_h36m_sequence(coords_3d)
    artifact = arrays_to_pose3d_artifact(
        coords_3d=coords_3d,
        confidences=h36m_conf,
        fps=fps,
        pose_type=PoseType.FALLBACK_2D,
        source_view=SourceView.LEFT,
        model_info=ModelInfo(pose2d="spike-a2-fixture", pose3d="none-2d-fallback"),
    )

    assert len(artifact.frames) == 45
    assert tuple(j.name for j in artifact.frames[0].joints) == H36M_17_JOINTS
    assert np.allclose(norm_3d[:, 0, :], 0.0)
    # Check occluded left_wrist (H36M index 13) was interpolated and kept low confidence
    occluded_joint = artifact.frames[17].joints[13]
    assert occluded_joint.name == "left_wrist"
    assert occluded_joint.confidence < 0.2
    assert np.isfinite(occluded_joint.x) and np.isfinite(occluded_joint.y)

    # Check mean bone length after normalization is ~1.0
    bone_lens = [
        np.linalg.norm(norm_3d[:, b, :] - norm_3d[:, a, :], axis=-1)
        for a, b in H36M_17_BONES
    ]
    post_mean = float(np.mean(bone_lens))
    assert abs(post_mean - 1.0) < 1e-4

    print("Spike A2 verification PASSED:")
    print(f"  Frames: {len(artifact.frames)} @ {artifact.fps} fps")
    print(f"  Joint order: {len(H36M_17_JOINTS)} canonical H36M-17 joints verified")
    print(f"  Pre-norm mean bone length: {mean_bone:.2f}px -> Post-norm mean: {post_mean:.4f}")
    print(f"  Occluded left_wrist@frame17: x={occluded_joint.x}, y={occluded_joint.y}, conf={occluded_joint.confidence}")

    out_path = ROOT / "spikes" / "a2_verified_fixture.json"
    out_path.write_text(
        json.dumps(artifact.model_dump(mode="json"), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"  Saved fixture: {out_path}")


if __name__ == "__main__":
    main()

from __future__ import annotations

from typing import Optional

import numpy as np

from app.models.schemas import (
    H36M_17_JOINTS,
    ModelInfo,
    NormalizationInfo,
    Pose3DArtifact,
    PoseFrame,
    PoseJoint,
    PoseType,
    SourceView,
)

# Standard 16 anatomical bone edges in H36M-17 joint index space.
H36M_17_BONES: tuple[tuple[int, int], ...] = (
    (0, 1),   # pelvis -> right_hip
    (1, 2),   # right_hip -> right_knee
    (2, 3),   # right_knee -> right_ankle
    (0, 4),   # pelvis -> left_hip
    (4, 5),   # left_hip -> left_knee
    (5, 6),   # left_knee -> left_ankle
    (0, 7),   # pelvis -> spine
    (7, 8),   # spine -> thorax
    (8, 9),   # thorax -> neck/nose
    (9, 10),  # neck/nose -> head
    (8, 11),  # thorax -> left_shoulder
    (11, 12), # left_shoulder -> left_elbow
    (12, 13), # left_elbow -> left_wrist
    (8, 14),  # thorax -> right_shoulder
    (14, 15), # right_shoulder -> right_elbow
    (15, 16), # right_elbow -> right_wrist
)


def interpolate_low_confidence(
    coords: np.ndarray,
    confidences: np.ndarray,
    *,
    min_confidence: float = 0.2,
) -> tuple[np.ndarray, np.ndarray]:
    """
    Temporally interpolate missing/occluded joints while preserving low confidence.

    Args:
        coords: shape (T, J, D) where D is 2 or 3.
        confidences: shape (T, J) in [0, 1].
    Returns:
        (filled_coords, clamped_confidences) with identical shapes and no NaN/Inf.
    """
    filled = np.array(coords, dtype=np.float64, copy=True)
    confs = np.clip(np.nan_to_num(confidences, nan=0.0, posinf=1.0, neginf=0.0), 0.0, 1.0)
    num_frames, num_joints, dims = filled.shape

    for j in range(num_joints):
        finite_mask = np.all(np.isfinite(filled[:, j, :]), axis=-1)
        valid_mask = finite_mask & (confs[:, j] >= min_confidence)
        valid_idx = np.flatnonzero(valid_mask)

        if valid_idx.size == 0:
            filled[:, j, :] = 0.0
            confs[:, j] = 0.0
            continue

        if valid_idx.size == num_frames:
            continue

        all_idx = np.arange(num_frames, dtype=np.float64)
        for d in range(dims):
            filled[:, j, d] = np.interp(
                all_idx,
                valid_idx.astype(np.float64),
                filled[valid_idx, j, d],
            )
        # Preserve low confidence (< min_confidence) for interpolated frames so DTW knows.
        missing_mask = ~valid_mask
        confs[missing_mask, j] = np.minimum(confs[missing_mask, j], min_confidence * 0.5)

    return filled, confs


def coco17_to_h36m17(
    coco_xy: np.ndarray,
    coco_conf: np.ndarray,
    *,
    min_confidence: float = 0.2,
) -> tuple[np.ndarray, np.ndarray]:
    """
    Convert COCO-17 2D keypoints (YOLO-pose / ViTPose) into canonical H36M-17 order.

    Follows the standard Human3.6M / MotionBERT / TCPFormer mapping:
      0 pelvis        = 0.5 * (left_hip[11] + right_hip[12])
      1 right_hip     = right_hip[12]
      2 right_knee    = right_knee[14]
      3 right_ankle   = right_ankle[16]
      4 left_hip      = left_hip[11]
      5 left_knee     = left_knee[13]
      6 left_ankle    = left_ankle[15]
      7 spine         = 0.5 * (pelvis + thorax)
      8 thorax        = 0.5 * (left_shoulder[5] + right_shoulder[6])
      9 neck          = nose[0] (TCPFormer/MotionBERT slot 9)
      10 head         = 0.5 * (left_eye[1] + right_eye[2]) (or extrapolated from thorax->nose)
      11 left_shoulder  = left_shoulder[5]
      12 left_elbow     = left_elbow[7]
      13 left_wrist     = left_wrist[9]
      14 right_shoulder = right_shoulder[6]
      15 right_elbow    = right_elbow[8]
      16 right_wrist    = right_wrist[10]
    """
    if coco_xy.ndim != 3 or coco_xy.shape[1:] != (17, 2):
        raise ValueError(f"Expected coco_xy shape (T, 17, 2), got {coco_xy.shape}")
    if coco_conf.ndim != 2 or coco_conf.shape != coco_xy.shape[:2]:
        raise ValueError(f"Expected coco_conf shape (T, 17), got {coco_conf.shape}")

    xy, conf = interpolate_low_confidence(coco_xy, coco_conf, min_confidence=min_confidence)
    num_frames = xy.shape[0]
    h36m = np.zeros((num_frames, 17, 2), dtype=np.float64)
    h36m_conf = np.zeros((num_frames, 17), dtype=np.float64)

    pelvis = 0.5 * (xy[:, 11] + xy[:, 12])
    pelvis_c = np.minimum(conf[:, 11], conf[:, 12])

    thorax = 0.5 * (xy[:, 5] + xy[:, 6])
    thorax_c = np.minimum(conf[:, 5], conf[:, 6])

    spine = 0.5 * (pelvis + thorax)
    spine_c = np.minimum(pelvis_c, thorax_c)

    # Head: prefer eye midpoint when both eyes are confident; else extrapolate thorax -> nose.
    eyes_mid = 0.5 * (xy[:, 1] + xy[:, 2])
    eyes_c = np.minimum(conf[:, 1], conf[:, 2])
    extrap_head = xy[:, 0] + 0.35 * (xy[:, 0] - thorax)
    extrap_c = np.minimum(conf[:, 0], thorax_c) * 0.8
    use_eyes = (eyes_c >= min_confidence)[:, None]
    head = np.where(use_eyes, eyes_mid, extrap_head)
    head_c = np.where(eyes_c >= min_confidence, eyes_c, extrap_c)

    h36m[:, 0] = pelvis
    h36m_conf[:, 0] = pelvis_c

    direct_map = (
        (1, 12),
        (2, 14),
        (3, 16),
        (4, 11),
        (5, 13),
        (6, 15),
        (9, 0),
        (11, 5),
        (12, 7),
        (13, 9),
        (14, 6),
        (15, 8),
        (16, 10),
    )
    for dst, src in direct_map:
        h36m[:, dst] = xy[:, src]
        h36m_conf[:, dst] = conf[:, src]

    h36m[:, 7] = spine
    h36m_conf[:, 7] = spine_c
    h36m[:, 8] = thorax
    h36m_conf[:, 8] = thorax_c
    h36m[:, 10] = head
    h36m_conf[:, 10] = head_c

    return h36m, np.clip(h36m_conf, 0.0, 1.0)


def normalize_h36m_sequence(
    coords_3d: np.ndarray,
    *,
    eps: float = 1e-6,
) -> tuple[np.ndarray, float]:
    """
    Center every frame on pelvis (joint 0) and scale by sequence mean bone length.

    Args:
        coords_3d: shape (T, 17, 3)
    Returns:
        (normalized_coords_3d, mean_bone_length)
    """
    if coords_3d.ndim != 3 or coords_3d.shape[1:] != (17, 3):
        raise ValueError(f"Expected coords_3d shape (T, 17, 3), got {coords_3d.shape}")

    centered = np.array(coords_3d, dtype=np.float64, copy=True)
    centered -= centered[:, 0:1, :]

    bone_lengths = []
    for a, b in H36M_17_BONES:
        lengths = np.linalg.norm(centered[:, b, :] - centered[:, a, :], axis=-1)
        bone_lengths.append(lengths)
    all_lengths = np.stack(bone_lengths, axis=-1)  # (T, 16)
    positive = all_lengths[all_lengths > eps]
    mean_bone = float(np.mean(positive)) if positive.size > 0 else 1.0
    if mean_bone <= eps:
        mean_bone = 1.0

    normalized = centered / mean_bone
    # Guarantee exact zero at root pelvis after float division.
    normalized[:, 0, :] = 0.0
    return normalized, mean_bone


def arrays_to_pose3d_artifact(
    *,
    coords_3d: np.ndarray,
    confidences: np.ndarray,
    fps: float,
    pose_type: PoseType,
    source_view: SourceView,
    model_info: ModelInfo,
    facing_canonicalized: bool = False,
) -> Pose3DArtifact:
    """Build a schema-validated Pose3DArtifact from (T, 17, 3) and (T, 17) arrays."""
    normalized, _ = normalize_h36m_sequence(coords_3d)
    confs = np.clip(np.nan_to_num(confidences, nan=0.0), 0.0, 1.0)
    num_frames = normalized.shape[0]
    duration_ms = int(round((num_frames / fps) * 1000.0)) if num_frames > 0 else 0

    frames: list[PoseFrame] = []
    for idx in range(num_frames):
        time_ms = int(round((idx / fps) * 1000.0))
        joints = [
            PoseJoint(
                name=H36M_17_JOINTS[j],
                x=round(float(normalized[idx, j, 0]), 5),
                y=round(float(normalized[idx, j, 1]), 5),
                z=round(float(normalized[idx, j, 2]), 5),
                confidence=round(float(confs[idx, j]), 4),
            )
            for j in range(len(H36M_17_JOINTS))
        ]
        frames.append(PoseFrame(index=idx, timeMs=time_ms, joints=joints))

    return Pose3DArtifact(
        schemaVersion="1.0",
        skeleton="h36m_17",
        poseType=pose_type,
        sourceView=source_view,
        coordinateSystem="root_relative_right_handed",
        units="normalized",
        normalization=NormalizationInfo(
            rootJoint="pelvis",
            scaleMethod="mean_bone_length",
            facingCanonicalized=facing_canonicalized,
        ),
        modelInfo=model_info,
        fps=float(fps),
        durationMs=duration_ms,
        frames=frames,
        views=None,
    )


def synthesize_standing_motion_h36m(
    *,
    num_frames: int,
    fps: float,
    phase_offset: float = 0.0,
    left_elbow_bias_rad: float = 0.0,
) -> tuple[np.ndarray, np.ndarray]:
    """Generate a plausible synthetic H36M-17 3D dance/arm-raise motion for mock fixtures & tests."""
    t = np.arange(num_frames, dtype=np.float64) / max(fps, 1.0)
    coords = np.zeros((num_frames, 17, 3), dtype=np.float64)
    confs = np.full((num_frames, 17), 0.96, dtype=np.float64)

    # Static torso/legs with slight knee bounce
    bounce = 0.03 * np.sin(2.0 * np.pi * 0.5 * t + phase_offset)
    coords[:, 0] = [0.0, 0.0, 0.0]  # pelvis
    coords[:, 1] = [0.11, 0.0, 0.0]  # right_hip
    coords[:, 2, 0] = 0.12
    coords[:, 2, 1] = -0.42 + bounce
    coords[:, 2, 2] = 0.05
    coords[:, 3, 0] = 0.12
    coords[:, 3, 1] = -0.84 + bounce

    coords[:, 4] = [-0.11, 0.0, 0.0]  # left_hip
    coords[:, 5, 0] = -0.12
    coords[:, 5, 1] = -0.42 + bounce
    coords[:, 5, 2] = 0.05
    coords[:, 6, 0] = -0.12
    coords[:, 6, 1] = -0.84 + bounce

    coords[:, 7] = [0.0, 0.24, 0.0]   # spine
    coords[:, 8] = [0.0, 0.48, 0.0]   # thorax
    coords[:, 9] = [0.0, 0.58, 0.02]  # neck
    coords[:, 10] = [0.0, 0.72, 0.01] # head

    coords[:, 11] = [-0.18, 0.46, 0.0]  # left_shoulder
    coords[:, 14] = [0.18, 0.46, 0.0]   # right_shoulder

    # Dynamic arm choreography
    arm_angle = 0.7 + 0.65 * np.sin(2.0 * np.pi * 0.35 * t + phase_offset)
    left_angle = arm_angle + left_elbow_bias_rad

    # Left arm
    coords[:, 12, 0] = -0.18 - 0.28 * np.cos(left_angle)
    coords[:, 12, 1] = 0.46 + 0.28 * np.sin(left_angle)
    coords[:, 12, 2] = 0.06 * np.sin(left_angle)

    coords[:, 13, 0] = coords[:, 12, 0] - 0.25 * np.cos(left_angle + 0.35)
    coords[:, 13, 1] = coords[:, 12, 1] + 0.25 * np.sin(left_angle + 0.35)
    coords[:, 13, 2] = coords[:, 12, 2] + 0.05

    # Right arm
    coords[:, 15, 0] = 0.18 + 0.28 * np.cos(arm_angle)
    coords[:, 15, 1] = 0.46 + 0.28 * np.sin(arm_angle)
    coords[:, 15, 2] = 0.06 * np.sin(arm_angle)

    coords[:, 16, 0] = coords[:, 15, 0] + 0.25 * np.cos(arm_angle + 0.35)
    coords[:, 16, 1] = coords[:, 15, 1] + 0.25 * np.sin(arm_angle + 0.35)
    coords[:, 16, 2] = coords[:, 15, 2] + 0.05

    return coords, confs

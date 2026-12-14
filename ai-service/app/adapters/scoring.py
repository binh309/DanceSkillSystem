from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np

from app.config import ScoringDefaults
from app.core.errors import ServiceError
from app.models.schemas import (
    DeviationUnit,
    ErrorCode,
    H36M_17_JOINTS,
    JobStage,
    MistakeItem,
    Pose3DArtifact,
    Severity,
    TimelinePoint,
)

# 8 primary anatomical joint angle triplets (parent, vertex_joint, child) in H36M-17 index space.
ANGLE_TRIPLETS: tuple[tuple[str, int, int, int], ...] = (
    ("left_elbow", 11, 12, 13),
    ("right_elbow", 14, 15, 16),
    ("left_shoulder", 8, 11, 12),
    ("right_shoulder", 8, 14, 15),
    ("left_knee", 4, 5, 6),
    ("right_knee", 1, 2, 3),
    ("left_hip", 7, 4, 5),
    ("right_hip", 7, 1, 2),
)

JOINT_VI_NAMES: dict[str, str] = {
    "left_elbow": "khuỷu tay trái",
    "right_elbow": "khuỷu tay phải",
    "left_shoulder": "vai trái",
    "right_shoulder": "vai phải",
    "left_knee": "đầu gối trái",
    "right_knee": "đầu gối phải",
    "left_hip": "hông trái",
    "right_hip": "hông phải",
}


@dataclass
class GradingOutput:
    score: float
    summary_comment: str
    mistakes: list[MistakeItem]
    timeline: list[TimelinePoint]


def pose_artifact_to_arrays(
    artifact: Pose3DArtifact,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Convert Pose3DArtifact into (coords[T,17,3], confs[T,17], time_ms[T])."""
    num_frames = len(artifact.frames)
    coords = np.zeros((num_frames, 17, 3), dtype=np.float64)
    confs = np.zeros((num_frames, 17), dtype=np.float64)
    times = np.zeros((num_frames,), dtype=np.int64)

    for i, frame in enumerate(artifact.frames):
        times[i] = int(frame.timeMs)
        for j, joint in enumerate(frame.joints):
            coords[i, j, 0] = joint.x
            coords[i, j, 1] = joint.y
            coords[i, j, 2] = joint.z
            confs[i, j] = joint.confidence
    return coords, confs, times


def compute_joint_angles_deg(coords: np.ndarray) -> np.ndarray:
    """Compute the 8 primary joint angles in degrees for each frame -> shape (T, 8)."""
    num_frames = coords.shape[0]
    angles = np.zeros((num_frames, len(ANGLE_TRIPLETS)), dtype=np.float64)

    for k, (_name, p_idx, v_idx, c_idx) in enumerate(ANGLE_TRIPLETS):
        v1 = coords[:, p_idx, :] - coords[:, v_idx, :]
        v2 = coords[:, c_idx, :] - coords[:, v_idx, :]
        n1 = np.linalg.norm(v1, axis=-1)
        n2 = np.linalg.norm(v2, axis=-1)
        denom = np.maximum(n1 * n2, 1e-8)
        cos_val = np.clip(np.sum(v1 * v2, axis=-1) / denom, -1.0, 1.0)
        angles[:, k] = np.degrees(np.arccos(cos_val))

    return angles


def align_dtw_sakoe_chiba(
    student_feat: np.ndarray,
    ref_feat: np.ndarray,
    *,
    band_ratio: float = 0.35,
) -> np.ndarray:
    """
    Sakoe-Chiba banded DTW returning aligned_ref_idx of shape (N,),
    mapping each student frame i in [0..N-1] to its aligned reference frame j in [0..M-1].
    """
    n = student_feat.shape[0]
    m = ref_feat.shape[0]
    if n == 0 or m == 0:
        raise ValueError("Cannot run DTW on empty sequences.")
    if n == 1:
        return np.zeros((1,), dtype=np.int64)
    if m == 1:
        return np.zeros((n,), dtype=np.int64)

    band = max(abs(n - m) + 15, int(np.ceil(max(n, m) * band_ratio)))
    inf = 1e18
    dp = np.full((n + 1, m + 1), inf, dtype=np.float64)
    dp[0, 0] = 0.0

    # Precompute pairwise Euclidean distances within band row by row (memory-light).
    for i in range(1, n + 1):
        center = int(round((i - 1) * (m - 1) / max(n - 1, 1))) + 1
        j_start = max(1, center - band)
        j_end = min(m, center + band)
        dists = np.linalg.norm(ref_feat[j_start - 1 : j_end] - student_feat[i - 1], axis=-1)
        prev_row = dp[i - 1]
        cur_row = dp[i]
        for offset, j in enumerate(range(j_start, j_end + 1)):
            best_prev = prev_row[j - 1]
            if prev_row[j] < best_prev:
                best_prev = prev_row[j]
            if cur_row[j - 1] < best_prev:
                best_prev = cur_row[j - 1]
            cur_row[j] = dists[offset] + best_prev

    # Backtrack warping path
    i, j = n, m
    mapping: list[list[int]] = [[] for _ in range(n)]
    while i > 0 and j > 0:
        mapping[i - 1].append(j - 1)
        candidates = (
            (dp[i - 1, j - 1], i - 1, j - 1),
            (dp[i - 1, j], i - 1, j),
            (dp[i, j - 1], i, j - 1),
        )
        _, i, j = min(candidates, key=lambda item: item[0])

    aligned = np.zeros((n,), dtype=np.int64)
    for idx in range(n):
        if mapping[idx]:
            aligned[idx] = int(round(float(np.median(mapping[idx]))))
        elif idx > 0:
            aligned[idx] = aligned[idx - 1]
    return aligned


def grade_poses(
    *,
    student_pose: Pose3DArtifact,
    reference_pose: Pose3DArtifact,
    scoring: ScoringDefaults,
    min_mistake_duration_ms: int = 350,
    timeline_interval_ms: int = 500,
    max_mistakes: int = 8,
) -> GradingOutput:
    """
    Align normalized H36M-17 sequences via DTW and compute explainable score,
    mistakes, timeline, and Vietnamese summaryComment per API_CONTRACT.md §5 & §11.
    """
    if student_pose.skeleton != reference_pose.skeleton:
        raise ServiceError(
            status_code=400,
            code=ErrorCode.REFERENCE_POSE_INVALID,
            message=(
                f"Skeleton mismatch: student='{student_pose.skeleton}' vs "
                f"reference='{reference_pose.skeleton}'."
            ),
            stage=JobStage.ALIGNMENT.value,
            retryable=False,
        )
    if student_pose.poseType != reference_pose.poseType:
        raise ServiceError(
            status_code=400,
            code=ErrorCode.REFERENCE_POSE_INVALID,
            message=(
                f"Pose type mismatch: student='{student_pose.poseType.value}' vs "
                f"reference='{reference_pose.poseType.value}'."
            ),
            stage=JobStage.ALIGNMENT.value,
            retryable=False,
        )
    if not student_pose.frames or not reference_pose.frames:
        raise ServiceError(
            status_code=400,
            code=ErrorCode.REFERENCE_POSE_INVALID,
            message="Both student and reference poses must contain at least one frame.",
            stage=JobStage.ALIGNMENT.value,
            retryable=False,
        )

    s_coords, s_conf, s_times = pose_artifact_to_arrays(student_pose)
    r_coords, r_conf, r_times = pose_artifact_to_arrays(reference_pose)

    s_angles = compute_joint_angles_deg(s_coords)
    r_angles = compute_joint_angles_deg(r_coords)

    w_ang = float(scoring.joint_angles_weight)
    w_pos = float(scoring.normalized_positions_weight)
    total_w = max(w_ang + w_pos, 1e-8)
    w_ang /= total_w
    w_pos /= total_w

    # Build combined feature vectors for DTW alignment
    s_feat = np.concatenate(
        [
            (s_angles / 45.0) * np.sqrt(w_ang),
            s_coords[:, 1:, :].reshape(s_coords.shape[0], -1) * np.sqrt(w_pos),
        ],
        axis=-1,
    )
    r_feat = np.concatenate(
        [
            (r_angles / 45.0) * np.sqrt(w_ang),
            r_coords[:, 1:, :].reshape(r_coords.shape[0], -1) * np.sqrt(w_pos),
        ],
        axis=-1,
    )

    aligned_ref_idx = align_dtw_sakoe_chiba(s_feat, r_feat)
    r_angles_aligned = r_angles[aligned_ref_idx]
    r_coords_aligned = r_coords[aligned_ref_idx]
    r_conf_aligned = r_conf[aligned_ref_idx]
    r_times_aligned = r_times[aligned_ref_idx]

    # Per-frame, per-joint angle deviations (degrees)
    angle_err_deg = np.abs(s_angles - r_angles_aligned)  # (N, 8)
    angle_weights = np.zeros_like(angle_err_deg)
    for k, (_name, p_idx, v_idx, c_idx) in enumerate(ANGLE_TRIPLETS):
        s_c = np.minimum(np.minimum(s_conf[:, p_idx], s_conf[:, v_idx]), s_conf[:, c_idx])
        r_c = np.minimum(
            np.minimum(r_conf_aligned[:, p_idx], r_conf_aligned[:, v_idx]),
            r_conf_aligned[:, c_idx],
        )
        angle_weights[:, k] = np.clip(np.minimum(s_c, r_c), 0.1, 1.0)

    mean_angle_err = np.sum(angle_err_deg * angle_weights, axis=-1) / np.sum(angle_weights, axis=-1)
    angle_scores = 100.0 * np.exp(-mean_angle_err / 45.0)

    # Per-frame normalized 3D position error (excluding root pelvis index 0)
    joint_dists = np.linalg.norm(s_coords[:, 1:, :] - r_coords_aligned[:, 1:, :], axis=-1)
    pos_weights = np.clip(np.minimum(s_conf[:, 1:], r_conf_aligned[:, 1:]), 0.1, 1.0)
    mean_pos_err = np.sum(joint_dists * pos_weights, axis=-1) / np.sum(pos_weights, axis=-1)
    pos_scores = 100.0 * np.exp(-mean_pos_err / 0.85)

    frame_scores = np.clip(w_ang * angle_scores + w_pos * pos_scores, 0.0, 100.0)
    overall_score = round(float(np.mean(frame_scores)), 1)

    # Detect sustained per-joint angle mistake windows
    low_t = float(scoring.low_threshold)
    med_t = float(scoring.medium_threshold)
    high_t = float(scoring.high_threshold)
    frame_period_ms = int(round(1000.0 / max(student_pose.fps, 1.0)))
    raw_mistakes: list[tuple[int, float, MistakeItem]] = []

    for k, (joint_name, _p, _v, _c) in enumerate(ANGLE_TRIPLETS):
        errs = angle_err_deg[:, k]
        confs = angle_weights[:, k]
        is_bad = (errs >= low_t) & (confs >= 0.2)

        start_idx: Optional[int] = None
        for i in range(len(is_bad) + 1):
            active = bool(is_bad[i]) if i < len(is_bad) else False
            if active and start_idx is None:
                start_idx = i
            elif not active and start_idx is not None:
                end_idx = i - 1
                start_ms = int(s_times[start_idx])
                end_ms = int(s_times[end_idx]) + frame_period_ms
                if (end_ms - start_ms) >= min_mistake_duration_ms:
                    mean_dev = round(float(np.mean(errs[start_idx : end_idx + 1])), 1)
                    if mean_dev >= high_t:
                        severity = Severity.HIGH
                        sev_rank = 3
                    elif mean_dev >= med_t:
                        severity = Severity.MEDIUM
                        sev_rank = 2
                    else:
                        severity = Severity.LOW
                        sev_rank = 1

                    mid_idx = (start_idx + end_idx) // 2
                    vi_joint = JOINT_VI_NAMES.get(joint_name, joint_name)
                    item = MistakeItem(
                        code="JOINT_ANGLE_DEVIATION",
                        joint=joint_name,
                        startMs=start_ms,
                        endMs=end_ms,
                        severity=severity,
                        deviation=mean_dev,
                        unit=DeviationUnit.DEG,
                        refTimeMs=int(r_times_aligned[mid_idx]),
                        message=f"{vi_joint.capitalize()} lệch khoảng {mean_dev:.1f} độ.",
                    )
                    raw_mistakes.append((sev_rank, mean_dev, item))
                start_idx = None

    raw_mistakes.sort(key=lambda item: (item[0], item[1]), reverse=True)
    mistakes = [item[2] for item in raw_mistakes[:max_mistakes]]

    # Build timeline sampled roughly every timeline_interval_ms (default 500 ms)
    step = max(1, int(round((timeline_interval_ms / 1000.0) * student_pose.fps)))
    sample_indices = list(range(0, len(frame_scores), step))
    if sample_indices[-1] != len(frame_scores) - 1:
        sample_indices.append(len(frame_scores) - 1)

    timeline: list[TimelinePoint] = []
    for idx in sample_indices:
        k_worst = int(np.argmax(angle_err_deg[idx]))
        worst_val = float(angle_err_deg[idx, k_worst])
        worst_joint: Optional[str] = (
            ANGLE_TRIPLETS[k_worst][0] if worst_val >= low_t else None
        )
        timeline.append(
            TimelinePoint(
                timeMs=int(s_times[idx]),
                score=round(float(frame_scores[idx]), 1),
                worstJoint=worst_joint,
                refTimeMs=int(r_times_aligned[idx]),
            )
        )

    if mistakes:
        top = mistakes[0]
        vi_joint = JOINT_VI_NAMES.get(top.joint, top.joint)
        summary_comment = (
            f"Điểm: {overall_score:.1f}/100. Cần cải thiện {vi_joint} "
            f"ở giây {top.startMs / 1000:.1f}–{top.endMs / 1000:.1f} "
            f"(lệch {top.deviation:.1f} độ)."
        )
    else:
        summary_comment = f"Điểm: {overall_score:.1f}/100. Động tác khớp tốt với bài mẫu."

    return GradingOutput(
        score=overall_score,
        summary_comment=summary_comment,
        mistakes=mistakes,
        timeline=timeline,
    )

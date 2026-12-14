"""
Spike A1 Feasibility & Benchmark Runner — Portable (Colab GPU / Local GPU / CPU).

Calls the reusable production modules in app/adapters/* (no Colab-specific paths),
records actual GPU type, peak VRAM (MB), per-stage latency, and compatibility,
and exports contract-compliant pose3d.json, result.json, report.html, and report.zip.

Usage (from ai-service/):
    python spikes/spike_tcpformer.py --video sample_teacher.mp4 --student sample_student.mp4 \
        --fps 15 --yolo-model yolo11s-pose.pt --pose3d-backend tcpformer \
        --tcpformer-repo ../TCPFormer --tcpformer-ckpt ../checkpoints/tcpformer_81.bin \
        --out-dir spikes/a1_export
"""
from __future__ import annotations

import argparse
import json
import platform
import sys
import time
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.adapters.canonical_pose import arrays_to_pose3d_artifact
from app.adapters.pose2d import YoloPose2DAdapter
from app.adapters.pose3d import Fallback2DPose3DAdapter, Pose3DAdapter, TCPFormerPose3DAdapter
from app.adapters.report_renderer import write_job_artifacts
from app.adapters.scoring import grade_poses
from app.adapters.video_io import sample_video_frames
from app.config import ScoringDefaults
from app.core.device import get_peak_vram_mb, reset_peak_vram, select_device
from app.models.schemas import (
    ArtifactsInfo,
    JobResponse,
    JobStage,
    JobStatus,
    JobType,
    ModelInfo,
    Pose3DArtifact,
    SourceView,
    utc_now_iso,
)


def _extract_clip(
    *,
    video_path: Path,
    target_fps: int,
    pose2d: YoloPose2DAdapter,
    pose3d: Pose3DAdapter,
    source_view: SourceView,
) -> tuple[Pose3DArtifact, dict[str, Any]]:
    t0 = time.perf_counter()
    sampled = sample_video_frames(
        video_path,
        target_fps=target_fps,
        min_duration_sec=1.0,  # Allow short spike test clips
        max_duration_sec=120.0,
    )
    t_sample = time.perf_counter() - t0

    t1 = time.perf_counter()
    p2d = pose2d.extract(sampled.frames, sampled.width, sampled.height)
    t_pose2d = time.perf_counter() - t1

    t2 = time.perf_counter()
    p3d = pose3d.lift(p2d.h36m_2d, p2d.h36m_conf, sampled.width, sampled.height)
    t_pose3d = time.perf_counter() - t2

    artifact = arrays_to_pose3d_artifact(
        coords_3d=p3d.coords_3d,
        confidences=p2d.h36m_conf,
        fps=sampled.effective_fps,
        pose_type=p3d.pose_type,
        source_view=source_view,
        model_info=ModelInfo(pose2d=p2d.model_id, pose3d=p3d.model_id),
        facing_canonicalized=False,
    )
    metrics = {
        "video": video_path.name,
        "resolution": f"{sampled.width}x{sampled.height}",
        "durationSec": round(sampled.duration_sec, 2),
        "framesSampled": len(sampled.frames),
        "effectiveFps": round(sampled.effective_fps, 2),
        "validPersonFrameRatio": round(p2d.valid_frame_ratio, 4),
        "poseType": artifact.poseType.value,
        "sampleSec": round(t_sample, 3),
        "pose2dSec": round(t_pose2d, 3),
        "pose3dSec": round(t_pose3d, 3),
    }
    return artifact, metrics


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Spike A1: Portable YOLO-pose + TCPFormer benchmark & fixture exporter"
    )
    parser.add_argument("--video", required=True, type=Path, help="Teacher/reference video path")
    parser.add_argument("--student", default=None, type=Path, help="Optional student video path for grading")
    parser.add_argument("--fps", default=15, type=int, help="Target FPS (10..30)")
    parser.add_argument("--device", default="auto", type=str, help="auto | cuda | cpu")
    parser.add_argument("--yolo-model", default="yolo11s-pose.pt", type=str)
    parser.add_argument(
        "--pose3d-backend",
        default="auto",
        choices=("auto", "tcpformer", "fallback_2d"),
    )
    parser.add_argument("--tcpformer-repo", default="", type=str)
    parser.add_argument("--tcpformer-ckpt", default="", type=str)
    parser.add_argument("--tcpformer-cfg", default="", type=str)
    parser.add_argument("--clip-len", default=81, type=int)
    parser.add_argument("--out-dir", default=Path("spikes/a1_export"), type=Path)
    args = parser.parse_args()

    dev = select_device(args.device)
    reset_peak_vram()

    torch_ver = "not-installed"
    cuda_ver = "none"
    try:
        import torch  # type: ignore

        torch_ver = str(torch.__version__)
        cuda_ver = str(torch.version.cuda or "none")
    except Exception:
        pass

    pose2d = YoloPose2DAdapter(model_name=args.yolo_model, requested_device=args.device)

    use_tcpformer = args.pose3d_backend == "tcpformer" or (
        args.pose3d_backend == "auto" and bool(args.tcpformer_repo and args.tcpformer_ckpt)
    )
    if use_tcpformer:
        pose3d: Pose3DAdapter = TCPFormerPose3DAdapter(
            repo_dir=args.tcpformer_repo,
            checkpoint_path=args.tcpformer_ckpt,
            config_path=args.tcpformer_cfg,
            clip_len=args.clip_len,
            requested_device=args.device,
        )
        backend_label = "tcpformer"
    else:
        pose3d = Fallback2DPose3DAdapter()
        backend_label = "fallback_2d"

    t_total_start = time.perf_counter()
    out_dir: Path = args.out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    ref_pose, ref_metrics = _extract_clip(
        video_path=args.video.resolve(),
        target_fps=args.fps,
        pose2d=pose2d,
        pose3d=pose3d,
        source_view=SourceView.LEFT,
    )

    scoring_defaults = ScoringDefaults()
    scoring_cfg = scoring_defaults.to_dict(args.fps)
    now_iso = utc_now_iso()

    # Export reference artifacts
    ref_dir = out_dir / "reference"
    ref_job = JobResponse(
        jobId="spike_a1_ref",
        jobType=JobType.REFERENCE,
        status=JobStatus.COMPLETED,
        stage=JobStage.COMPLETED,
        progress=100,
        score=None,
        summaryComment=None,
        mistakes=[],
        timeline=[],
        artifacts=ArtifactsInfo(
            pose3dUrl="/v1/artifacts/spike_a1_ref/pose3d.json",
            reportHtmlUrl="/v1/artifacts/spike_a1_ref/report.html",
            reportZipUrl="/v1/artifacts/spike_a1_ref/report.zip",
        ),
        error=None,
        createdAt=now_iso,
        startedAt=now_iso,
        completedAt=utc_now_iso(),
    )
    write_job_artifacts(
        artifact_dir=ref_dir,
        job=ref_job,
        metadata={"exerciseTitle": f"Spike A1 Reference ({args.video.name})"},
        pose3d=ref_pose,
        scoring_config=scoring_cfg,
        generate_report=True,
    )

    student_metrics: Optional[dict[str, Any]] = None
    grading_summary: Optional[dict[str, Any]] = None

    if args.student is not None:
        stu_pose, student_metrics = _extract_clip(
            video_path=args.student.resolve(),
            target_fps=args.fps,
            pose2d=pose2d,
            pose3d=pose3d,
            source_view=SourceView.LEFT,
        )
        t_score0 = time.perf_counter()
        graded = grade_poses(
            student_pose=stu_pose,
            reference_pose=ref_pose,
            scoring=scoring_defaults,
        )
        t_score = time.perf_counter() - t_score0

        grade_dir = out_dir / "grading"
        grade_job = JobResponse(
            jobId="spike_a1_grade",
            jobType=JobType.GRADING,
            status=JobStatus.COMPLETED,
            stage=JobStage.COMPLETED,
            progress=100,
            score=graded.score,
            summaryComment=graded.summary_comment,
            mistakes=graded.mistakes,
            timeline=graded.timeline,
            artifacts=ArtifactsInfo(
                pose3dUrl="/v1/artifacts/spike_a1_grade/pose3d.json",
                reportHtmlUrl="/v1/artifacts/spike_a1_grade/report.html",
                reportZipUrl="/v1/artifacts/spike_a1_grade/report.zip",
            ),
            error=None,
            createdAt=now_iso,
            startedAt=now_iso,
            completedAt=utc_now_iso(),
        )
        write_job_artifacts(
            artifact_dir=grade_dir,
            job=grade_job,
            metadata={"exerciseTitle": f"Spike A1 Grading ({args.student.name})"},
            pose3d=stu_pose,
            scoring_config=scoring_cfg,
            generate_report=True,
        )
        grading_summary = {
            "score": graded.score,
            "summaryComment": graded.summary_comment,
            "mistakeCount": len(graded.mistakes),
            "timelineCount": len(graded.timeline),
            "scoringSec": round(t_score, 3),
        }

    benchmark = {
        "recordedAt": utc_now_iso(),
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "torch": torch_ver,
            "cuda": cuda_ver,
            "device": dev.device,
            "cudaAvailable": dev.cuda_available,
            "gpuName": dev.gpu_name,
            "totalVramMb": dev.total_vram_mb,
            "peakVramMb": get_peak_vram_mb(),
        },
        "models": {
            "pose2d": pose2d.model_id,
            "pose3dBackend": backend_label,
            "pose3d": pose3d.model_id,
            "clipLen": args.clip_len,
            "targetFps": args.fps,
        },
        "reference": ref_metrics,
        "student": student_metrics,
        "grading": grading_summary,
        "totalSec": round(time.perf_counter() - t_total_start, 3),
    }

    bench_path = out_dir / "a1_benchmark.json"
    bench_path.write_text(json.dumps(benchmark, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(benchmark, indent=2, ensure_ascii=False))
    print(f"\nExported Spike A1 artifacts and benchmark to: {out_dir}")


if __name__ == "__main__":
    main()

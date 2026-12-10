"""
Spike A1 Feasibility Runner — YOLO-pose + TCPFormer on RTX 2060 6 GB (WSL2/Ubuntu).

Usage (on the Windows 10 WSL2/Ubuntu GPU machine):
    python spikes/spike_tcpformer.py --video /path/to/sample.mp4 --fps 15 \
        --yolo-model yolo11s-pose.pt \
        --tcpformer-repo /path/to/TCPFormer \
        --tcpformer-ckpt /path/to/tcpformer_81.bin

Outputs measured latency, peak CUDA VRAM (MB), and validates emitted H36M-17 JSON
against the frozen API_CONTRACT.md v0.1 schema.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.adapters.canonical_pose import arrays_to_pose3d_artifact, coco17_to_h36m17
from app.models.schemas import ModelInfo, PoseType, SourceView


def sample_video_frames(video_path: Path, target_fps: float) -> tuple[list[np.ndarray], float, tuple[int, int]]:
    import cv2  # type: ignore

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise RuntimeError(f"Could not open video: {video_path}")

    src_fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    step = max(1.0, src_fps / target_fps)

    frames: list[np.ndarray] = []
    idx = 0
    next_pick = 0.0
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        if idx >= int(round(next_pick)):
            frames.append(frame)
            next_pick += step
        idx += 1
    cap.release()
    effective_fps = min(src_fps, target_fps)
    return frames, float(effective_fps), (width, height)


def run_yolo_pose(frames: list[np.ndarray], model_name: str, device: str) -> tuple[np.ndarray, np.ndarray]:
    from ultralytics import YOLO  # type: ignore

    model = YOLO(model_name)
    num_frames = len(frames)
    coco_xy = np.full((num_frames, 17, 2), np.nan, dtype=np.float64)
    coco_conf = np.zeros((num_frames, 17), dtype=np.float64)

    for i, frame in enumerate(frames):
        results = model.predict(frame, device=device, verbose=False)
        if not results or results[0].keypoints is None or len(results[0].keypoints) == 0:
            continue
        kpts = results[0].keypoints
        xy_all = kpts.xy.cpu().numpy()       # (N, 17, 2)
        conf_all = kpts.conf.cpu().numpy()   # (N, 17)
        if xy_all.shape[0] == 0:
            continue
        # Select highest average-confidence person track for single-person spike.
        best_idx = int(np.argmax(np.mean(conf_all, axis=1)))
        coco_xy[i] = xy_all[best_idx]
        coco_conf[i] = conf_all[best_idx]

    return coco_xy, coco_conf


def normalize_2d_screen(h36m_2d: np.ndarray, width: int, height: int) -> np.ndarray:
    """Standard screen-space normalization [-1, 1] used by Human3.6M 2D->3D lifters."""
    out = np.zeros_like(h36m_2d, dtype=np.float32)
    out[..., 0] = (h36m_2d[..., 0] / width) * 2.0 - 1.0
    out[..., 1] = (h36m_2d[..., 1] / width) * 2.0 - (height / width)
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="Spike A1: YOLO-pose + TCPFormer VRAM/latency benchmark")
    parser.add_argument("--video", required=True, type=Path)
    parser.add_argument("--fps", default=15.0, type=float)
    parser.add_argument("--yolo-model", default="yolo11s-pose.pt")
    parser.add_argument("--tcpformer-repo", default="", type=str)
    parser.add_argument("--tcpformer-ckpt", default="", type=str)
    parser.add_argument("--out", default="spikes/a1_output_pose3d.json", type=Path)
    args = parser.parse_args()

    import torch  # type: ignore

    has_cuda = torch.cuda.is_available()
    device = "cuda:0" if has_cuda else "cpu"
    print(f"Device: {device} | CUDA available: {has_cuda}")
    if has_cuda:
        print(f"GPU: {torch.cuda.get_device_name(0)}")
        torch.cuda.reset_peak_memory_stats()

    t0 = time.perf_counter()
    frames, eff_fps, (w, h) = sample_video_frames(args.video, args.fps)
    t_sample = time.perf_counter() - t0
    print(f"Sampled {len(frames)} frames ({w}x{h}) @ {eff_fps:.1f} fps in {t_sample:.2f}s")

    t1 = time.perf_counter()
    coco_xy, coco_conf = run_yolo_pose(frames, args.yolo_model, device)
    t_pose2d = time.perf_counter() - t1
    h36m_2d, h36m_conf = coco17_to_h36m17(coco_xy, coco_conf)
    norm_2d = normalize_2d_screen(h36m_2d, w, h)
    print(f"Pose2D ({args.yolo_model}) + H36M-17 mapping finished in {t_pose2d:.2f}s")

    pose_type = PoseType.FALLBACK_2D
    pose3d_name = "none-2d-fallback"
    coords_3d = np.zeros((len(frames), 17, 3), dtype=np.float64)
    coords_3d[:, :, 0] = norm_2d[:, :, 0]
    coords_3d[:, :, 1] = -norm_2d[:, :, 1]

    if args.tcpformer_repo and args.tcpformer_ckpt:
        # Hook point to load the verified TCPFormer model class from the cloned repo.
        repo_path = Path(args.tcpformer_repo).resolve()
        ckpt_path = Path(args.tcpformer_ckpt).resolve()
        if not repo_path.is_dir() or not ckpt_path.is_file():
            raise FileNotFoundError("Check --tcpformer-repo and --tcpformer-ckpt paths.")
        print(f"TCPFormer repo={repo_path}, ckpt={ckpt_path}")
        print("NOTE: Wire exact TCPFormer model constructor once checkpoint architecture config is confirmed in WSL2.")

    artifact = arrays_to_pose3d_artifact(
        coords_3d=coords_3d,
        confidences=h36m_conf,
        fps=eff_fps,
        pose_type=pose_type,
        source_view=SourceView.LEFT,
        model_info=ModelInfo(pose2d=args.yolo_model, pose3d=pose3d_name),
    )

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(artifact.model_dump(mode="json"), indent=2), encoding="utf-8")

    peak_vram_mb = (
        torch.cuda.max_memory_allocated() / (1024 * 1024) if has_cuda else 0.0
    )
    print(f"Peak CUDA VRAM: {peak_vram_mb:.1f} MB")
    print(f"Validated Pose3D JSON written to: {args.out}")


if __name__ == "__main__":
    main()

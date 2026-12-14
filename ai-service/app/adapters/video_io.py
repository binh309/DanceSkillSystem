from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import httpx
import numpy as np
from pydantic import ValidationError

from app.core.errors import ServiceError
from app.models.schemas import ErrorCode, JobStage, Pose3DArtifact

# Accepted container signatures:
# - MP4 / MOV (ISO Base Media File Format): bytes 4..8 == b"ftyp"
# - WebM / Matroska (EBML): bytes 0..4 == b"\x1a\x45\xdf\xa3"
_EBML_MAGIC = b"\x1a\x45\xdf\xa3"
_ISOBMFF_BOX = b"ftyp"
_MAX_POSE_JSON_BYTES = 25 * 1024 * 1024  # 25 MB safety limit for reference pose JSON


@dataclass
class SampledVideo:
    frames: list[np.ndarray]
    effective_fps: float
    source_fps: float
    width: int
    height: int
    duration_sec: float


def validate_container_magic(header: bytes) -> str:
    """Validate container magic bytes without trusting filename or Content-Type headers."""
    if len(header) >= 4 and header[:4] == _EBML_MAGIC:
        return "webm"
    if len(header) >= 12 and header[4:8] == _ISOBMFF_BOX:
        return "mp4_or_mov"
    raise ServiceError(
        status_code=415,
        code=ErrorCode.INVALID_VIDEO,
        message="Unsupported media container; expected validated .mp4, .mov, or .webm.",
        stage=JobStage.VALIDATING.value,
        retryable=False,
    )


def download_video_streamed(
    url: str,
    dest_path: Path,
    *,
    max_size_mb: int = 100,
    timeout_sec: float = 60.0,
    client: Optional[httpx.Client] = None,
) -> Path:
    """
    Stream-download a video from HTTP(S) while enforcing max size and magic-byte validation.
    """
    max_bytes = max(1, int(max_size_mb)) * 1024 * 1024
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    own_client = client is None
    http = client or httpx.Client(timeout=timeout_sec, follow_redirects=True)

    try:
        try:
            with http.stream("GET", url) as resp:
                if resp.status_code >= 400:
                    raise ServiceError(
                        status_code=502,
                        code=ErrorCode.VIDEO_DOWNLOAD_FAILED,
                        message=f"Video URL returned HTTP {resp.status_code}.",
                        stage=JobStage.DOWNLOADING.value,
                        retryable=resp.status_code >= 500 or resp.status_code == 429,
                    )

                content_length = resp.headers.get("content-length")
                if content_length and content_length.isdigit() and int(content_length) > max_bytes:
                    raise ServiceError(
                        status_code=413,
                        code=ErrorCode.INVALID_VIDEO,
                        message=f"Video exceeds maximum allowed size of {max_size_mb} MB.",
                        stage=JobStage.DOWNLOADING.value,
                        retryable=False,
                    )

                total = 0
                header_buf = bytearray()
                checked_magic = False
                with dest_path.open("wb") as fp:
                    for chunk in resp.iter_bytes(chunk_size=65536):
                        if not chunk:
                            continue
                        total += len(chunk)
                        if total > max_bytes:
                            raise ServiceError(
                                status_code=413,
                                code=ErrorCode.INVALID_VIDEO,
                                message=f"Video exceeds maximum allowed size of {max_size_mb} MB.",
                                stage=JobStage.DOWNLOADING.value,
                                retryable=False,
                            )
                        if not checked_magic:
                            header_buf.extend(chunk[: 32 - len(header_buf)])
                            if len(header_buf) >= 12:
                                validate_container_magic(bytes(header_buf))
                                checked_magic = True
                        fp.write(chunk)

                if total == 0:
                    raise ServiceError(
                        status_code=422,
                        code=ErrorCode.INVALID_VIDEO,
                        message="Downloaded video file is empty.",
                        stage=JobStage.VALIDATING.value,
                        retryable=False,
                    )
                if not checked_magic:
                    validate_container_magic(bytes(header_buf))

        except ServiceError:
            if dest_path.exists():
                dest_path.unlink(missing_ok=True)
            raise
        except httpx.HTTPError as exc:
            if dest_path.exists():
                dest_path.unlink(missing_ok=True)
            raise ServiceError(
                status_code=502,
                code=ErrorCode.VIDEO_DOWNLOAD_FAILED,
                message=f"Failed to download video: {type(exc).__name__}",
                stage=JobStage.DOWNLOADING.value,
                retryable=True,
            ) from exc
    finally:
        if own_client:
            http.close()

    return dest_path


def download_reference_pose(
    url: str,
    *,
    timeout_sec: float = 60.0,
    client: Optional[httpx.Client] = None,
) -> Pose3DArtifact:
    """Download and strictly validate a canonical reference pose3d.json artifact."""
    own_client = client is None
    http = client or httpx.Client(timeout=timeout_sec, follow_redirects=True)
    try:
        try:
            with http.stream("GET", url) as resp:
                if resp.status_code >= 400:
                    raise ServiceError(
                        status_code=400,
                        code=ErrorCode.REFERENCE_POSE_INVALID,
                        message=f"Reference pose URL returned HTTP {resp.status_code}.",
                        stage=JobStage.DOWNLOADING.value,
                        retryable=resp.status_code >= 500,
                    )
                buf = bytearray()
                for chunk in resp.iter_bytes(chunk_size=65536):
                    buf.extend(chunk)
                    if len(buf) > _MAX_POSE_JSON_BYTES:
                        raise ServiceError(
                            status_code=400,
                            code=ErrorCode.REFERENCE_POSE_INVALID,
                            message="Reference pose JSON exceeds maximum allowed size.",
                            stage=JobStage.VALIDATING.value,
                            retryable=False,
                        )
        except ServiceError:
            raise
        except httpx.HTTPError as exc:
            raise ServiceError(
                status_code=502,
                code=ErrorCode.VIDEO_DOWNLOAD_FAILED,
                message=f"Failed to download reference pose: {type(exc).__name__}",
                stage=JobStage.DOWNLOADING.value,
                retryable=True,
            ) from exc
    finally:
        if own_client:
            http.close()

    try:
        raw = json.loads(buf.decode("utf-8"))
        artifact = Pose3DArtifact.model_validate(raw)
    except (UnicodeDecodeError, json.JSONDecodeError, ValidationError) as exc:
        raise ServiceError(
            status_code=400,
            code=ErrorCode.REFERENCE_POSE_INVALID,
            message=f"Invalid canonical reference pose JSON: {type(exc).__name__}",
            stage=JobStage.VALIDATING.value,
            retryable=False,
        ) from exc

    if not artifact.frames:
        raise ServiceError(
            status_code=400,
            code=ErrorCode.REFERENCE_POSE_INVALID,
            message="Reference pose contains zero frames.",
            stage=JobStage.VALIDATING.value,
            retryable=False,
        )
    return artifact


def sample_video_frames(
    video_path: Path,
    *,
    target_fps: int = 15,
    min_duration_sec: float = 3.0,
    max_duration_sec: float = 120.0,
    max_dimension: int = 960,
) -> SampledVideo:
    """
    Decode and validate a local video file with OpenCV, sampling frames at target_fps.
    Downscales frames exceeding max_dimension to keep memory/VRAM predictable on all GPUs.
    """
    try:
        import cv2  # type: ignore
    except ImportError as exc:
        raise ServiceError(
            status_code=503,
            code=ErrorCode.SERVICE_UNAVAILABLE,
            message="OpenCV (cv2) is not installed in this environment.",
            stage=JobStage.VALIDATING.value,
            retryable=True,
        ) from exc

    # Re-verify container magic for local files (e.g., when called from spikes/tests).
    with video_path.open("rb") as fp:
        validate_container_magic(fp.read(32))

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise ServiceError(
            status_code=422,
            code=ErrorCode.INVALID_VIDEO,
            message="Could not decode video stream (file may be corrupt).",
            stage=JobStage.VALIDATING.value,
            retryable=False,
        )

    try:
        src_fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        if src_fps <= 0.0 or not np.isfinite(src_fps):
            src_fps = 30.0
        frame_count_est = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        if frame_count_est > 0:
            est_dur = frame_count_est / src_fps
            if est_dur > max_duration_sec + 1.0:
                raise ServiceError(
                    status_code=422,
                    code=ErrorCode.INVALID_VIDEO,
                    message=(
                        f"Video duration ({est_dur:.1f}s) exceeds maximum allowed "
                        f"{max_duration_sec:.0f}s."
                    ),
                    stage=JobStage.VALIDATING.value,
                    retryable=False,
                )

        step = max(1.0, src_fps / float(target_fps))
        effective_fps = min(src_fps, float(target_fps))
        frames: list[np.ndarray] = []
        total_read = 0
        next_pick = 0.0
        out_w, out_h = 0, 0
        max_source_frames = int(np.ceil((max_duration_sec + 1.0) * src_fps))

        while True:
            ok, frame = cap.read()
            if not ok:
                break
            total_read += 1
            if total_read > max_source_frames:
                raise ServiceError(
                    status_code=422,
                    code=ErrorCode.INVALID_VIDEO,
                    message=f"Video duration exceeds maximum allowed {max_duration_sec:.0f}s.",
                    stage=JobStage.VALIDATING.value,
                    retryable=False,
                )
            if (total_read - 1) >= int(round(next_pick)):
                h, w = frame.shape[:2]
                if max(h, w) > max_dimension:
                    scale = max_dimension / float(max(h, w))
                    new_w = max(2, int(round(w * scale)))
                    new_h = max(2, int(round(h * scale)))
                    frame = cv2.resize(frame, (new_w, new_h), interpolation=cv2.INTER_AREA)
                out_h, out_w = frame.shape[:2]
                frames.append(frame)
                next_pick += step
    finally:
        cap.release()

    if total_read == 0 or not frames:
        raise ServiceError(
            status_code=422,
            code=ErrorCode.INVALID_VIDEO,
            message="Video contains no decodable frames.",
            stage=JobStage.VALIDATING.value,
            retryable=False,
        )

    duration_sec = total_read / src_fps
    if duration_sec < min_duration_sec:
        raise ServiceError(
            status_code=422,
            code=ErrorCode.INVALID_VIDEO,
            message=(
                f"Video duration ({duration_sec:.2f}s) is shorter than minimum "
                f"{min_duration_sec:.1f}s."
            ),
            stage=JobStage.VALIDATING.value,
            retryable=False,
        )
    if duration_sec > max_duration_sec:
        raise ServiceError(
            status_code=422,
            code=ErrorCode.INVALID_VIDEO,
            message=(
                f"Video duration ({duration_sec:.1f}s) exceeds maximum allowed "
                f"{max_duration_sec:.0f}s."
            ),
            stage=JobStage.VALIDATING.value,
            retryable=False,
        )

    return SampledVideo(
        frames=frames,
        effective_fps=effective_fps,
        source_fps=src_fps,
        width=out_w,
        height=out_h,
        duration_sec=duration_sec,
    )

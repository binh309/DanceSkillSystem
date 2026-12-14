from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional

import numpy as np

from app.adapters.canonical_pose import coco17_to_h36m17
from app.core.device import clear_cuda_cache, select_device
from app.core.errors import ServiceError
from app.models.schemas import ErrorCode, JobStage


@dataclass
class Pose2DResult:
    h36m_2d: np.ndarray        # (T, 17, 2) in image pixel coordinates
    h36m_conf: np.ndarray      # (T, 17) in [0, 1]
    valid_frame_ratio: float
    model_id: str


def select_primary_person(
    xy_all: np.ndarray,
    conf_all: np.ndarray,
    boxes_xyxy: Optional[np.ndarray],
    prev_center: Optional[np.ndarray],
    frame_diag: float,
) -> tuple[int, np.ndarray]:
    """
    Choose the dominant subject among N detected people using confidence,
    relative bounding-box area, and spatial continuity from the previous frame.
    """
    num_people = xy_all.shape[0]
    best_idx = 0
    best_score = -1.0
    best_center = np.zeros(2, dtype=np.float64)

    for i in range(num_people):
        mean_conf = float(np.mean(conf_all[i]))
        if boxes_xyxy is not None and i < boxes_xyxy.shape[0]:
            x1, y1, x2, y2 = boxes_xyxy[i]
            area = max(1.0, float((x2 - x1) * (y2 - y1)))
            center = np.array([(x1 + x2) * 0.5, (y1 + y2) * 0.5], dtype=np.float64)
        else:
            valid = conf_all[i] >= 0.2
            pts = xy_all[i, valid] if np.any(valid) else xy_all[i]
            mins = np.min(pts, axis=0)
            maxs = np.max(pts, axis=0)
            area = max(1.0, float((maxs[0] - mins[0]) * (maxs[1] - mins[1])))
            center = 0.5 * (mins + maxs)

        area_norm = min(1.0, area / max(1.0, frame_diag * frame_diag * 0.25))
        continuity = 0.0
        if prev_center is not None and frame_diag > 0:
            dist_norm = float(np.linalg.norm(center - prev_center)) / frame_diag
            continuity = max(0.0, 1.0 - dist_norm * 2.5)

        score = 0.45 * mean_conf + 0.35 * area_norm + 0.20 * continuity
        if score > best_score:
            best_score = score
            best_idx = i
            best_center = center

    return best_idx, best_center


class Pose2DAdapter(ABC):
    @property
    @abstractmethod
    def model_id(self) -> str:
        ...

    @abstractmethod
    def extract(self, frames: list[np.ndarray], width: int, height: int) -> Pose2DResult:
        ...


class YoloPose2DAdapter(Pose2DAdapter):
    """Ultralytics YOLO-pose adapter producing canonical H36M-17 2D tracks (A6)."""

    def __init__(
        self,
        model_name: str = "yolo11s-pose.pt",
        *,
        requested_device: str = "auto",
        min_valid_frame_ratio: float = 0.20,
        min_person_confidence: float = 0.25,
    ) -> None:
        self._model_name = model_name
        self._requested_device = requested_device
        self._min_valid_frame_ratio = min_valid_frame_ratio
        self._min_person_confidence = min_person_confidence
        self._model = None

    @property
    def model_id(self) -> str:
        return f"yolo-pose:{self._model_name}"

    def _load_model(self):
        if self._model is not None:
            return self._model
        try:
            from ultralytics import YOLO  # type: ignore
        except ImportError as exc:
            raise ServiceError(
                status_code=503,
                code=ErrorCode.SERVICE_UNAVAILABLE,
                message="ultralytics is not installed in this environment.",
                stage=JobStage.POSE2D.value,
                retryable=True,
            ) from exc

        try:
            self._model = YOLO(self._model_name)
            return self._model
        except Exception as exc:
            raise ServiceError(
                status_code=500,
                code=ErrorCode.POSE2D_FAILED,
                message=f"Failed to load YOLO-pose model '{self._model_name}': {type(exc).__name__}",
                stage=JobStage.POSE2D.value,
                retryable=True,
            ) from exc

    def extract(self, frames: list[np.ndarray], width: int, height: int) -> Pose2DResult:
        if not frames:
            raise ServiceError(
                status_code=422,
                code=ErrorCode.INVALID_VIDEO,
                message="No video frames supplied to Pose2D extractor.",
                stage=JobStage.POSE2D.value,
                retryable=False,
            )

        model = self._load_model()
        dev_info = select_device(self._requested_device)
        num_frames = len(frames)
        coco_xy = np.full((num_frames, 17, 2), np.nan, dtype=np.float64)
        coco_conf = np.zeros((num_frames, 17), dtype=np.float64)

        frame_diag = float(np.hypot(width, height))
        prev_center: Optional[np.ndarray] = None
        detected_frames = 0

        try:
            for idx, frame in enumerate(frames):
                results = model.predict(
                    frame,
                    device=dev_info.device,
                    conf=self._min_person_confidence,
                    verbose=False,
                )
                if not results:
                    continue
                res0 = results[0]
                if res0.keypoints is None or res0.keypoints.xy is None:
                    continue

                xy_all = res0.keypoints.xy.detach().cpu().numpy()
                if xy_all.ndim != 3 or xy_all.shape[0] == 0 or xy_all.shape[1] != 17:
                    continue

                if res0.keypoints.conf is not None:
                    conf_all = res0.keypoints.conf.detach().cpu().numpy()
                else:
                    conf_all = np.ones((xy_all.shape[0], 17), dtype=np.float64) * 0.5

                boxes_xyxy = None
                if res0.boxes is not None and res0.boxes.xyxy is not None:
                    boxes_xyxy = res0.boxes.xyxy.detach().cpu().numpy()

                best_i, prev_center = select_primary_person(
                    xy_all, conf_all, boxes_xyxy, prev_center, frame_diag
                )
                if float(np.mean(conf_all[best_i])) < self._min_person_confidence * 0.5:
                    continue

                coco_xy[idx] = xy_all[best_i]
                coco_conf[idx] = conf_all[best_i]
                detected_frames += 1
        except ServiceError:
            raise
        except Exception as exc:
            raise ServiceError(
                status_code=500,
                code=ErrorCode.POSE2D_FAILED,
                message=f"YOLO-pose inference failed: {type(exc).__name__}",
                stage=JobStage.POSE2D.value,
                retryable=True,
            ) from exc
        finally:
            clear_cuda_cache()

        valid_ratio = detected_frames / float(num_frames)
        if valid_ratio < self._min_valid_frame_ratio:
            raise ServiceError(
                status_code=422,
                code=ErrorCode.NO_PERSON_DETECTED,
                message="No usable person track was detected in the submitted video.",
                stage=JobStage.POSE2D.value,
                retryable=False,
            )

        h36m_2d, h36m_conf = coco17_to_h36m17(coco_xy, coco_conf)
        return Pose2DResult(
            h36m_2d=h36m_2d,
            h36m_conf=h36m_conf,
            valid_frame_ratio=valid_ratio,
            model_id=self.model_id,
        )

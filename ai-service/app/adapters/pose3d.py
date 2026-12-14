from __future__ import annotations

import importlib
import sys
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import numpy as np

from app.core.device import clear_cuda_cache, select_device
from app.core.errors import ServiceError
from app.models.schemas import ErrorCode, JobStage, PoseType

# H36M-17 horizontal left/right swap indices for optional flip TTA.
H36M_LEFT_JOINTS = [4, 5, 6, 11, 12, 13]
H36M_RIGHT_JOINTS = [1, 2, 3, 14, 15, 16]


@dataclass
class Pose3DResult:
    coords_3d: np.ndarray   # (T, 17, 3) right-handed coordinates
    pose_type: PoseType
    model_id: str


def normalize_screen_coordinates(
    h36m_2d: np.ndarray, width: int, height: int
) -> np.ndarray:
    """
    Standard Human3.6M / VideoPose3D / MotionBERT / TCPFormer 2D normalization:
    maps x to [-1, 1] and y proportionally to [-H/W, H/W].
    """
    w = float(max(width, 1))
    h = float(max(height, 1))
    norm = np.zeros_like(h36m_2d, dtype=np.float32)
    norm[..., 0] = (h36m_2d[..., 0] / w) * 2.0 - 1.0
    norm[..., 1] = (h36m_2d[..., 1] / w) * 2.0 - (h / w)
    return norm


def build_sliding_windows(
    seq: np.ndarray, clip_len: int, stride: Optional[int] = None
) -> tuple[list[np.ndarray], list[int], int]:
    """
    Slice (T, J, C) into fixed-length windows of size clip_len with edge padding
    for short clips and overlap for long clips.
    """
    total = seq.shape[0]
    if total == 0:
        raise ValueError("Cannot build sliding windows from an empty sequence.")
    step = stride or max(1, clip_len // 2)

    if total <= clip_len:
        pad_count = clip_len - total
        if pad_count > 0:
            pad = np.repeat(seq[-1:], pad_count, axis=0)
            win = np.concatenate([seq, pad], axis=0)
        else:
            win = seq.copy()
        return [win], [0], total

    starts = list(range(0, total - clip_len + 1, step))
    if starts[-1] != total - clip_len:
        starts.append(total - clip_len)
    windows = [seq[s : s + clip_len].copy() for s in starts]
    return windows, starts, total


def merge_sliding_windows(
    window_preds: list[np.ndarray], starts: list[int], total_frames: int
) -> np.ndarray:
    """Overlap-average (W, clip_len, 17, 3) predictions back to (total_frames, 17, 3)."""
    if not window_preds:
        raise ValueError("No window predictions to merge.")
    clip_len = window_preds[0].shape[0]
    acc = np.zeros((total_frames, 17, 3), dtype=np.float64)
    weights = np.zeros((total_frames, 1, 1), dtype=np.float64)

    # Triangular blend weights reduce boundary discontinuities between windows.
    half = np.linspace(0.25, 1.0, num=max(1, clip_len // 2), dtype=np.float64)
    if clip_len % 2 == 0:
        win_w = np.concatenate([half, half[::-1]])
    else:
        win_w = np.concatenate([half, [1.0], half[::-1]])
    win_w = win_w[:clip_len, None, None]

    for pred, start in zip(window_preds, starts):
        end = min(total_frames, start + clip_len)
        valid_len = end - start
        acc[start:end] += pred[:valid_len] * win_w[:valid_len]
        weights[start:end] += win_w[:valid_len]

    weights = np.maximum(weights, 1e-8)
    return acc / weights


class Pose3DAdapter(ABC):
    @property
    @abstractmethod
    def model_id(self) -> str:
        ...

    @abstractmethod
    def lift(
        self,
        h36m_2d: np.ndarray,
        h36m_conf: np.ndarray,
        width: int,
        height: int,
    ) -> Pose3DResult:
        ...


class Fallback2DPose3DAdapter(Pose3DAdapter):
    """
    Documented D-009 fallback adapter: emits normalized right-handed H36M-17
    coordinates with z=0.0 and poseType='2d_fallback'.
    """

    @property
    def model_id(self) -> str:
        return "fallback-2d:1.0"

    def lift(
        self,
        h36m_2d: np.ndarray,
        h36m_conf: np.ndarray,
        width: int,
        height: int,
    ) -> Pose3DResult:
        norm_2d = normalize_screen_coordinates(h36m_2d, width, height)
        coords_3d = np.zeros((norm_2d.shape[0], 17, 3), dtype=np.float64)
        coords_3d[:, :, 0] = norm_2d[:, :, 0]
        coords_3d[:, :, 1] = -norm_2d[:, :, 1]  # Convert image Y-down to right-handed Y-up
        coords_3d[:, :, 2] = 0.0
        return Pose3DResult(
            coords_3d=coords_3d,
            pose_type=PoseType.FALLBACK_2D,
            model_id=self.model_id,
        )


def _strip_module_prefix(state_dict: dict[str, Any]) -> dict[str, Any]:
    return {
        (k[7:] if k.startswith("module.") else k): v
        for k, v in state_dict.items()
    }


class TCPFormerPose3DAdapter(Pose3DAdapter):
    """
    Adapter for the official TCPFormer 2D-to-3D temporal lifter (D-009).

    Loads model definition dynamically from TCPFORMER_REPO_DIR and weights from
    TCPFORMER_CHECKPOINT without hardcoding any machine- or Colab-specific path.
    Automatically selects CUDA or CPU via select_device().
    """

    def __init__(
        self,
        *,
        repo_dir: str,
        checkpoint_path: str,
        config_path: str = "",
        clip_len: int = 81,
        requested_device: str = "auto",
        use_flip_tta: bool = True,
    ) -> None:
        self._repo_dir = Path(repo_dir).resolve() if repo_dir else None
        self._checkpoint_path = Path(checkpoint_path).resolve() if checkpoint_path else None
        self._config_path = Path(config_path).resolve() if config_path else None
        self._clip_len = int(clip_len)
        self._requested_device = requested_device
        self._use_flip_tta = use_flip_tta
        self._model = None
        self._in_channels: int = 2
        self._device_str: str = "cpu"

    @property
    def model_id(self) -> str:
        ckpt_name = self._checkpoint_path.name if self._checkpoint_path else "unconfigured"
        return f"tcpformer:{ckpt_name}:len{self._clip_len}"

    def is_available(self) -> tuple[bool, Optional[str]]:
        if self._repo_dir is None or not self._repo_dir.is_dir():
            return False, "TCPFORMER_REPO_DIR is not configured or directory does not exist."
        if self._checkpoint_path is None or not self._checkpoint_path.is_file():
            return False, "TCPFORMER_CHECKPOINT is not configured or checkpoint file does not exist."
        return True, None

    def _load_yaml_config(self) -> dict[str, Any]:
        if self._config_path is None or not self._config_path.is_file():
            return {}
        import yaml  # type: ignore

        with self._config_path.open("r", encoding="utf-8") as fp:
            return yaml.safe_load(fp) or {}

    def _instantiate_tcpformer_model(self, cfg: dict[str, Any]):
        import inspect
        import torch.nn as nn  # type: ignore

        assert self._repo_dir is not None
        repo_str = str(self._repo_dir)
        if repo_str not in sys.path:
            sys.path.insert(0, repo_str)

        # Official AsukaCamellia/TCPFormer repo exposes model/Model.py -> MemoryInducedTransformer.
        candidates = [
            ("model.Model", "MemoryInducedTransformer"),
            ("model.TCPFormer", "MemoryInducedTransformer"),
            ("model.TCPFormer", "Model"),
            ("model.TCPFormer", "TCPFormer"),
            ("lib.model.TCPFormer", "Model"),
        ]
        model_cls = None
        last_err: Optional[Exception] = None
        for mod_name, cls_name in candidates:
            try:
                mod = importlib.import_module(mod_name)
                if hasattr(mod, cls_name):
                    model_cls = getattr(mod, cls_name)
                    break
            except Exception as exc:
                last_err = exc

        if model_cls is None:
            raise ServiceError(
                status_code=500,
                code=ErrorCode.POSE3D_FAILED,
                message=(
                    f"Could not import TCPFormer model class from '{self._repo_dir}': "
                    f"{type(last_err).__name__}: {last_err}" if last_err else "NotFound"
                ),
                stage=JobStage.POSE3D.value,
                retryable=False,
            )

        act_raw = cfg.get("act_layer", "gelu")
        act_map = {
            "gelu": nn.GELU,
            "relu": nn.ReLU,
            "silu": nn.SiLU,
        }
        act_layer = act_map.get(str(act_raw).lower(), nn.GELU) if isinstance(act_raw, str) else act_raw

        # Build kwargs from YAML config (TCPFormer_h36m_81.yaml) with matching defaults.
        dim_in = int(cfg.get("dim_in", 3))
        kwargs = {
            "n_layers": int(cfg.get("n_layers", 16)),
            "dim_in": dim_in,
            "dim_feat": int(cfg.get("dim_feat", 128)),
            "dim_rep": int(cfg.get("dim_rep", 512)),
            "dim_out": int(cfg.get("dim_out", 3)),
            "mlp_ratio": float(cfg.get("mlp_ratio", 4)),
            "act_layer": act_layer,
            "attn_drop": float(cfg.get("attn_drop", 0.0)),
            "drop": float(cfg.get("drop", 0.0)),
            "drop_path": float(cfg.get("drop_path", 0.0)),
            "use_layer_scale": bool(cfg.get("use_layer_scale", True)),
            "layer_scale_init_value": float(cfg.get("layer_scale_init_value", 1e-5)),
            "use_adaptive_fusion": bool(cfg.get("use_adaptive_fusion", True)),
            "num_heads": int(cfg.get("num_heads", 8)),
            "qkv_bias": bool(cfg.get("qkv_bias", False)),
            "qkv_scale": cfg.get("qkv_scale", None),
            "hierarchical": bool(cfg.get("hierarchical", False)),
            "use_temporal_similarity": bool(cfg.get("use_temporal_similarity", True)),
            "neighbour_num": int(cfg.get("neighbour_num", 2)),
            "temporal_connection_len": int(cfg.get("temporal_connection_len", 1)),
            "use_tcn": bool(cfg.get("use_tcn", False)),
            "graph_only": bool(cfg.get("graph_only", False)),
            "n_frames": int(cfg.get("n_frames", self._clip_len)),
            "num_joints": int(cfg.get("num_joints", 17)),
        }

        sig = inspect.signature(model_cls.__init__)
        valid_kwargs = {k: v for k, v in kwargs.items() if k in sig.parameters}
        self._in_channels = dim_in
        self._clip_len = int(kwargs["n_frames"])
        return model_cls(**valid_kwargs)

    def _load_model(self):
        if self._model is not None:
            return self._model

        ok, reason = self.is_available()
        if not ok:
            raise ServiceError(
                status_code=503,
                code=ErrorCode.SERVICE_UNAVAILABLE,
                message=reason or "TCPFormer adapter is not configured.",
                stage=JobStage.POSE3D.value,
                retryable=True,
            )

        import torch  # type: ignore

        dev_info = select_device(self._requested_device)
        self._device_str = dev_info.device

        cfg = self._load_yaml_config()
        model = self._instantiate_tcpformer_model(cfg)

        try:
            try:
                ckpt = torch.load(
                    str(self._checkpoint_path),
                    map_location="cpu",
                    weights_only=False,
                )
            except TypeError:
                ckpt = torch.load(str(self._checkpoint_path), map_location="cpu")

            if isinstance(ckpt, dict):
                if "model" in ckpt:
                    state = ckpt["model"]
                elif "model_pos" in ckpt:
                    state = ckpt["model_pos"]
                elif "state_dict" in ckpt:
                    state = ckpt["state_dict"]
                else:
                    state = ckpt
            else:
                state = ckpt

            state = _strip_module_prefix(state)
            # Detect input channel count (2 vs 3) from first projection weight if present.
            for key, tensor in state.items():
                if "joints_embed" in key and key.endswith("weight") and tensor.ndim == 2:
                    detected_in = int(tensor.shape[1])
                    if detected_in in (2, 3) and detected_in != self._in_channels:
                        cfg["dim_in"] = detected_in
                        model = self._instantiate_tcpformer_model(cfg)
                    break

            model.load_state_dict(state, strict=False)
            model.to(self._device_str)
            # Upstream TCPFormer stores layer_scale in a plain list moved to 'cuda'; align device.
            for module in model.modules():
                if hasattr(module, "layer_scale") and isinstance(module.layer_scale, list):
                    module.layer_scale = [p.to(self._device_str) for p in module.layer_scale]
            model.eval()
            self._model = model
            return self._model
        except ServiceError:
            raise
        except Exception as exc:
            raise ServiceError(
                status_code=500,
                code=ErrorCode.POSE3D_FAILED,
                message=f"Failed to load TCPFormer checkpoint: {type(exc).__name__}: {exc}",
                stage=JobStage.POSE3D.value,
                retryable=False,
            ) from exc

    def _predict_window(self, model, win: np.ndarray) -> np.ndarray:
        import torch  # type: ignore

        def _forward_np(arr: np.ndarray) -> np.ndarray:
            tensor = torch.from_numpy(arr[None, ...].astype(np.float32)).to(self._device_str)
            with torch.no_grad():
                pred = model(tensor)
            if isinstance(pred, (tuple, list)):
                pred = pred[0]
            return pred[0].detach().cpu().numpy().astype(np.float64)

        out = _forward_np(win)

        if self._use_flip_tta:
            flipped = win.copy()
            flipped[..., 0] *= -1.0
            flipped[:, H36M_LEFT_JOINTS + H36M_RIGHT_JOINTS] = flipped[
                :, H36M_RIGHT_JOINTS + H36M_LEFT_JOINTS
            ]
            f_pred = _forward_np(flipped)
            f_pred[..., 0] *= -1.0
            f_pred[:, H36M_LEFT_JOINTS + H36M_RIGHT_JOINTS] = f_pred[
                :, H36M_RIGHT_JOINTS + H36M_LEFT_JOINTS
            ]
            out = 0.5 * (out + f_pred)

        return out

    def lift(
        self,
        h36m_2d: np.ndarray,
        h36m_conf: np.ndarray,
        width: int,
        height: int,
    ) -> Pose3DResult:
        model = self._load_model()
        norm_2d = normalize_screen_coordinates(h36m_2d, width, height)

        if self._in_channels == 3:
            seq_in = np.concatenate(
                [norm_2d, h36m_conf[..., None].astype(np.float32)], axis=-1
            )
        else:
            seq_in = norm_2d

        windows, starts, total = build_sliding_windows(seq_in, clip_len=self._clip_len)
        try:
            preds = [self._predict_window(model, w) for w in windows]
        except Exception as exc:
            raise ServiceError(
                status_code=500,
                code=ErrorCode.POSE3D_FAILED,
                message=f"TCPFormer inference failed: {type(exc).__name__}",
                stage=JobStage.POSE3D.value,
                retryable=True,
            ) from exc
        finally:
            clear_cuda_cache()

        merged = merge_sliding_windows(preds, starts, total)
        # Convert H36M camera Y-down to canonical right-handed Y-up so head has positive Y.
        merged[:, :, 1] *= -1.0
        merged[:, :, 2] *= -1.0
        return Pose3DResult(
            coords_3d=merged,
            pose_type=PoseType.POSE_3D,
            model_id=self.model_id,
        )

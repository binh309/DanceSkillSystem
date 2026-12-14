from __future__ import annotations

import importlib.util
from dataclasses import dataclass


@dataclass(frozen=True)
class DeviceInfo:
    device: str
    cuda_available: bool
    gpu_name: str
    total_vram_mb: float


def select_device(requested: str = "auto") -> DeviceInfo:
    """
    Resolve compute device automatically (cuda -> cpu) without assuming Colab or GPU presence.

    Args:
        requested: "auto", "cuda", "cuda:0", or "cpu".
    """
    req = (requested or "auto").strip().lower()
    if importlib.util.find_spec("torch") is None:
        return DeviceInfo(device="cpu", cuda_available=False, gpu_name="cpu-only", total_vram_mb=0.0)

    try:
        import torch  # type: ignore

        has_cuda = bool(torch.cuda.is_available())
        if has_cuda and req != "cpu":
            dev = req if req.startswith("cuda") else "cuda:0"
            idx = int(dev.split(":")[1]) if ":" in dev else 0
            props = torch.cuda.get_device_properties(idx)
            total_mb = float(props.total_memory) / (1024.0 * 1024.0)
            return DeviceInfo(
                device=dev,
                cuda_available=True,
                gpu_name=str(props.name),
                total_vram_mb=round(total_mb, 1),
            )
    except Exception:
        pass

    return DeviceInfo(device="cpu", cuda_available=False, gpu_name="cpu", total_vram_mb=0.0)


def get_peak_vram_mb() -> float:
    if importlib.util.find_spec("torch") is None:
        return 0.0
    try:
        import torch  # type: ignore

        if torch.cuda.is_available():
            return round(float(torch.cuda.max_memory_allocated()) / (1024.0 * 1024.0), 2)
    except Exception:
        return 0.0
    return 0.0


def reset_peak_vram() -> None:
    if importlib.util.find_spec("torch") is None:
        return
    try:
        import torch  # type: ignore

        if torch.cuda.is_available():
            torch.cuda.reset_peak_memory_stats()
    except Exception:
        return


def clear_cuda_cache() -> None:
    if importlib.util.find_spec("torch") is None:
        return
    try:
        import torch  # type: ignore

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        return

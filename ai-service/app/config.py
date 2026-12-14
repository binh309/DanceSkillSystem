from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

SERVICE_VERSION = "0.1.0"


def _load_dotenv_if_present() -> None:
    """Load key=value pairs from ai-service/.env without overriding existing env vars."""
    env_path = Path(__file__).resolve().parent.parent / ".env"
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return int(raw)


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return float(raw)


@dataclass(frozen=True)
class ScoringDefaults:
    version: str = "1.0"
    alignment: str = "dtw"
    joint_angles_weight: float = 0.7
    normalized_positions_weight: float = 0.3
    low_threshold: float = 10.0
    medium_threshold: float = 20.0
    high_threshold: float = 35.0

    def to_dict(self, target_fps: int) -> dict:
        return {
            "version": self.version,
            "alignment": self.alignment,
            "targetFps": target_fps,
            "weights": {
                "jointAngles": self.joint_angles_weight,
                "normalizedPositions": self.normalized_positions_weight,
            },
            "severityThresholds": {
                "low": self.low_threshold,
                "medium": self.medium_threshold,
                "high": self.high_threshold,
            },
        }


@dataclass(frozen=True)
class Settings:
    ai_mode: str = "mock"
    host: str = "0.0.0.0"
    port: int = 8000
    api_key: str = ""
    public_base_url: str = ""
    storage_dir: Path = field(default_factory=lambda: Path("./data"))
    artifact_retention_hours: float = 24.0
    max_queue_size: int = 20
    mock_step_delay_ms: int = 150
    max_video_size_mb: int = 100
    min_video_duration_sec: float = 3.0
    max_video_duration_sec: float = 120.0
    download_timeout_sec: float = 60.0
    job_timeout_sec: float = 300.0
    default_target_fps: int = 15
    ai_device: str = "auto"
    pose2d_model: str = "yolo11s-pose.pt"
    pose3d_backend: str = "auto"
    tcpformer_repo_dir: str = ""
    tcpformer_checkpoint: str = ""
    tcpformer_config: str = ""
    tcpformer_clip_len: int = 81
    scoring: ScoringDefaults = field(default_factory=ScoringDefaults)

    @property
    def artifacts_dir(self) -> Path:
        return self.storage_dir / "artifacts"

    @property
    def db_path(self) -> Path:
        return self.storage_dir / "jobs.sqlite3"

    def build_public_path(self, relative_path: str) -> str:
        clean_rel = relative_path if relative_path.startswith("/") else f"/{relative_path}"
        base = self.public_base_url.rstrip("/")
        if base:
            return f"{base}{clean_rel}"
        return clean_rel

    @classmethod
    def from_env(cls) -> "Settings":
        _load_dotenv_if_present()
        mode = os.getenv("AI_MODE", "mock").strip().lower()
        if mode not in {"mock", "real"}:
            mode = "mock"
        storage_raw = os.getenv("STORAGE_DIR", "./data").strip() or "./data"
        return cls(
            ai_mode=mode,
            host=os.getenv("AI_HOST", "0.0.0.0").strip() or "0.0.0.0",
            port=_env_int("AI_PORT", 8000),
            api_key=os.getenv("AI_API_KEY", "").strip(),
            public_base_url=os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/"),
            storage_dir=Path(storage_raw).resolve(),
            artifact_retention_hours=_env_float("ARTIFACT_RETENTION_HOURS", 24.0),
            max_queue_size=_env_int("MAX_QUEUE_SIZE", 20),
            mock_step_delay_ms=_env_int("MOCK_STEP_DELAY_MS", 150),
            max_video_size_mb=_env_int("MAX_VIDEO_SIZE_MB", 100),
            min_video_duration_sec=_env_float("MIN_VIDEO_DURATION_SEC", 3.0),
            max_video_duration_sec=_env_float("MAX_VIDEO_DURATION_SEC", 120.0),
            download_timeout_sec=_env_float("DOWNLOAD_TIMEOUT_SEC", 60.0),
            job_timeout_sec=_env_float("JOB_TIMEOUT_SEC", 300.0),
            default_target_fps=_env_int("DEFAULT_TARGET_FPS", 15),
            ai_device=os.getenv("AI_DEVICE", "auto").strip().lower() or "auto",
            pose2d_model=os.getenv("POSE2D_MODEL", "yolo11s-pose.pt").strip(),
            pose3d_backend=os.getenv("POSE3D_BACKEND", "auto").strip().lower() or "auto",
            tcpformer_repo_dir=os.getenv("TCPFORMER_REPO_DIR", "").strip(),
            tcpformer_checkpoint=os.getenv("TCPFORMER_CHECKPOINT", "").strip(),
            tcpformer_config=os.getenv("TCPFORMER_CONFIG", "").strip(),
            tcpformer_clip_len=_env_int("TCPFORMER_CLIP_LEN", 81),
        )

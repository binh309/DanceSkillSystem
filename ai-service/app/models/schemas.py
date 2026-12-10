from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Optional
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

H36M_17_JOINTS: tuple[str, ...] = (
    "pelvis",
    "right_hip",
    "right_knee",
    "right_ankle",
    "left_hip",
    "left_knee",
    "left_ankle",
    "spine",
    "thorax",
    "neck",
    "head",
    "left_shoulder",
    "left_elbow",
    "left_wrist",
    "right_shoulder",
    "right_elbow",
    "right_wrist",
)

ALLOWED_METADATA_KEYS: tuple[str, ...] = (
    "postId",
    "courseId",
    "exerciseId",
    "exerciseTitle",
    "authorName",
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _validate_http_url(value: Optional[str], field_name: str) -> Optional[str]:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_name} must not be blank when provided.")
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"{field_name} must be a valid http or https URL.")
    return cleaned


class JobType(str, Enum):
    REFERENCE = "reference"
    GRADING = "grading"


class InputMode(str, Enum):
    MONOCULAR = "monocular"
    MULTIVIEW = "multiview"


class JobStatus(str, Enum):
    QUEUED = "queued"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


class JobStage(str, Enum):
    QUEUED = "queued"
    DOWNLOADING = "downloading"
    VALIDATING = "validating"
    POSE2D = "pose2d"
    POSE3D = "pose3d"
    ALIGNMENT = "alignment"
    SCORING = "scoring"
    REPORTING = "reporting"
    COMPLETED = "completed"
    FAILED = "failed"


class Severity(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class DeviationUnit(str, Enum):
    DEG = "deg"
    MS = "ms"
    NORM = "norm"


class PoseType(str, Enum):
    POSE_3D = "3d"
    FALLBACK_2D = "2d_fallback"


class SourceView(str, Enum):
    LEFT = "left"
    RIGHT = "right"
    FUSED = "fused"
    UNKNOWN = "unknown"


class ErrorCode(str, Enum):
    INVALID_REQUEST = "INVALID_REQUEST"
    UNAUTHORIZED = "UNAUTHORIZED"
    JOB_NOT_FOUND = "JOB_NOT_FOUND"
    IDEMPOTENCY_CONFLICT = "IDEMPOTENCY_CONFLICT"
    VIDEO_DOWNLOAD_FAILED = "VIDEO_DOWNLOAD_FAILED"
    INVALID_VIDEO = "INVALID_VIDEO"
    NO_PERSON_DETECTED = "NO_PERSON_DETECTED"
    REFERENCE_POSE_INVALID = "REFERENCE_POSE_INVALID"
    POSE2D_FAILED = "POSE2D_FAILED"
    POSE3D_FAILED = "POSE3D_FAILED"
    SCORING_FAILED = "SCORING_FAILED"
    REPORT_GENERATION_FAILED = "REPORT_GENERATION_FAILED"
    SERVICE_UNAVAILABLE = "SERVICE_UNAVAILABLE"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class HealthResponse(BaseModel):
    status: str
    mode: str
    gpuAvailable: bool
    queuedJobs: int
    runningJobs: int
    version: str


class VideosInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    leftUrl: Optional[str] = None
    rightUrl: Optional[str] = None

    @field_validator("leftUrl")
    @classmethod
    def check_left_url(cls, value: Optional[str]) -> Optional[str]:
        return _validate_http_url(value, "videos.leftUrl")

    @field_validator("rightUrl")
    @classmethod
    def check_right_url(cls, value: Optional[str]) -> Optional[str]:
        return _validate_http_url(value, "videos.rightUrl")


class JobOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    targetFps: int = Field(default=15, ge=10, le=30)
    generateReport: bool = True


class CreateJobRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    jobType: JobType
    inputMode: InputMode
    subjectId: str
    referencePoseUrl: Optional[str] = None
    videos: VideosInput
    metadata: Optional[dict[str, Any]] = None
    options: JobOptions = Field(default_factory=JobOptions)

    @field_validator("subjectId")
    @classmethod
    def check_subject_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("subjectId must be a non-empty string.")
        return cleaned

    @field_validator("referencePoseUrl")
    @classmethod
    def check_reference_pose_url(cls, value: Optional[str]) -> Optional[str]:
        return _validate_http_url(value, "referencePoseUrl")

    @model_validator(mode="after")
    def validate_business_rules(self) -> "CreateJobRequest":
        has_left = self.videos.leftUrl is not None
        has_right = self.videos.rightUrl is not None

        if not has_left and not has_right:
            raise ValueError("At least one of videos.leftUrl or videos.rightUrl is required.")

        if self.inputMode == InputMode.MULTIVIEW and not (has_left and has_right):
            raise ValueError("inputMode='multiview' requires both videos.leftUrl and videos.rightUrl.")

        if self.jobType == JobType.GRADING and self.referencePoseUrl is None:
            raise ValueError("jobType='grading' requires referencePoseUrl.")

        if self.jobType == JobType.REFERENCE and self.referencePoseUrl is not None:
            raise ValueError("jobType='reference' requires referencePoseUrl to be absent or null.")

        return self

    def sanitized_metadata(self) -> dict[str, str]:
        if not self.metadata:
            return {}
        sanitized: dict[str, str] = {}
        for key in ALLOWED_METADATA_KEYS:
            val = self.metadata.get(key)
            if val is not None:
                sanitized[key] = str(val).strip()[:200]
        return sanitized


class CreateJobResponse(BaseModel):
    jobId: str
    status: JobStatus
    statusUrl: str
    createdAt: str


class MistakeItem(BaseModel):
    code: str
    joint: str
    startMs: int = Field(ge=0)
    endMs: int = Field(ge=0)
    severity: Severity
    deviation: float
    unit: DeviationUnit
    refTimeMs: Optional[int] = Field(default=None, ge=0)
    message: str


class TimelinePoint(BaseModel):
    timeMs: int = Field(ge=0)
    score: float = Field(ge=0.0, le=100.0)
    worstJoint: Optional[str] = None
    refTimeMs: Optional[int] = Field(default=None, ge=0)


class ArtifactsInfo(BaseModel):
    pose3dUrl: str
    reportHtmlUrl: Optional[str] = None
    reportZipUrl: Optional[str] = None


class ErrorBody(BaseModel):
    code: ErrorCode
    message: str
    stage: str
    retryable: bool


class ErrorEnvelope(BaseModel):
    error: ErrorBody


class JobResponse(BaseModel):
    jobId: str
    jobType: JobType
    status: JobStatus
    stage: JobStage
    progress: int = Field(ge=0, le=100)
    score: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    summaryComment: Optional[str] = None
    mistakes: list[MistakeItem] = Field(default_factory=list)
    timeline: list[TimelinePoint] = Field(default_factory=list)
    artifacts: Optional[ArtifactsInfo] = None
    error: Optional[ErrorBody] = None
    createdAt: str
    startedAt: Optional[str] = None
    completedAt: Optional[str] = None


class PoseJoint(BaseModel):
    name: str
    x: float
    y: float
    z: float
    confidence: float = Field(ge=0.0, le=1.0)


class PoseFrame(BaseModel):
    index: int = Field(ge=0)
    timeMs: int = Field(ge=0)
    joints: list[PoseJoint]

    @field_validator("joints")
    @classmethod
    def validate_h36m_joints(cls, joints: list[PoseJoint]) -> list[PoseJoint]:
        if len(joints) != len(H36M_17_JOINTS):
            raise ValueError(f"Each frame must contain exactly {len(H36M_17_JOINTS)} joints.")
        names = tuple(j.name for j in joints)
        if names != H36M_17_JOINTS:
            raise ValueError("Joints must match exact H36M-17 canonical order.")
        return joints


class NormalizationInfo(BaseModel):
    rootJoint: str = "pelvis"
    scaleMethod: str = "mean_bone_length"
    facingCanonicalized: bool = False


class ModelInfo(BaseModel):
    pose2d: str
    pose3d: str


class PoseViewData(BaseModel):
    sourceView: SourceView
    poseType: PoseType
    fps: float = Field(gt=0)
    frames: list[PoseFrame]


class Pose3DArtifact(BaseModel):
    schemaVersion: str = "1.0"
    skeleton: str = "h36m_17"
    poseType: PoseType = PoseType.POSE_3D
    sourceView: SourceView = SourceView.UNKNOWN
    coordinateSystem: str = "root_relative_right_handed"
    units: str = "normalized"
    normalization: NormalizationInfo = Field(default_factory=NormalizationInfo)
    modelInfo: ModelInfo
    fps: float = Field(gt=0)
    durationMs: int = Field(ge=0)
    frames: list[PoseFrame]
    views: Optional[list[PoseViewData]] = None

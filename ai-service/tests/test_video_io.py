from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from app.adapters.canonical_pose import (
    arrays_to_pose3d_artifact,
    synthesize_standing_motion_h36m,
)
from app.adapters.video_io import (
    download_reference_pose,
    download_video_streamed,
    validate_container_magic,
)
from app.core.errors import ServiceError
from app.models.schemas import ErrorCode, ModelInfo, PoseType, SourceView


def test_validate_container_magic_accepts_mp4_mov_and_webm() -> None:
    mp4_header = b"\x00\x00\x00\x20ftypisom\x00\x00\x02\x00"
    webm_header = b"\x1a\x45\xdf\xa3\x9f\x42\x86\x81\x01"
    assert validate_container_magic(mp4_header) == "mp4_or_mov"
    assert validate_container_magic(webm_header) == "webm"

    with pytest.raises(ServiceError) as exc_info:
        validate_container_magic(b"<html>not a video</html>")
    assert exc_info.value.status_code == 415
    assert exc_info.value.body.code == ErrorCode.INVALID_VIDEO


def test_download_video_streamed_enforces_size_limit_and_magic(tmp_path: Path) -> None:
    # 1) Valid MP4 header passes
    valid_bytes = b"\x00\x00\x00\x18ftypmp42" + (b"\x00" * 1024)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/ok.mp4":
            return httpx.Response(200, content=valid_bytes)
        if request.url.path == "/too-big.mp4":
            return httpx.Response(
                200,
                content=b"\x00\x00\x00\x18ftypmp42" + (b"\x00" * (2 * 1024 * 1024)),
            )
        if request.url.path == "/fake.mp4":
            return httpx.Response(200, content=b"PLAIN TEXT DISGUISED AS MP4")
        return httpx.Response(503, text="upstream down")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        out_ok = download_video_streamed(
            "http://media.local/ok.mp4",
            tmp_path / "ok.mp4",
            max_size_mb=1,
            client=client,
        )
        assert out_ok.is_file()
        assert out_ok.stat().st_size == len(valid_bytes)

        # 2) Exceeds max_size_mb (1 MB) -> 413 INVALID_VIDEO and partial file removed
        big_dest = tmp_path / "big.mp4"
        with pytest.raises(ServiceError) as big_err:
            download_video_streamed(
                "http://media.local/too-big.mp4",
                big_dest,
                max_size_mb=1,
                client=client,
            )
        assert big_err.value.status_code == 413
        assert big_err.value.body.code == ErrorCode.INVALID_VIDEO
        assert not big_dest.exists()

        # 3) Wrong magic bytes disguised with .mp4 extension -> 415 INVALID_VIDEO
        fake_dest = tmp_path / "fake.mp4"
        with pytest.raises(ServiceError) as fake_err:
            download_video_streamed(
                "http://media.local/fake.mp4",
                fake_dest,
                max_size_mb=1,
                client=client,
            )
        assert fake_err.value.status_code == 415
        assert fake_err.value.body.code == ErrorCode.INVALID_VIDEO
        assert not fake_dest.exists()

        # 4) HTTP 503 -> retryable VIDEO_DOWNLOAD_FAILED
        with pytest.raises(ServiceError) as http_err:
            download_video_streamed(
                "http://media.local/down.mp4",
                tmp_path / "down.mp4",
                max_size_mb=1,
                client=client,
            )
        assert http_err.value.body.code == ErrorCode.VIDEO_DOWNLOAD_FAILED
        assert http_err.value.body.retryable is True
    finally:
        client.close()


def test_download_reference_pose_validates_canonical_schema() -> None:
    coords, confs = synthesize_standing_motion_h36m(num_frames=30, fps=15.0)
    artifact = arrays_to_pose3d_artifact(
        coords_3d=coords,
        confidences=confs,
        fps=15.0,
        pose_type=PoseType.POSE_3D,
        source_view=SourceView.LEFT,
        model_info=ModelInfo(pose2d="test", pose3d="test"),
    )
    valid_json = json.dumps(artifact.model_dump(mode="json"))

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/valid.json":
            return httpx.Response(200, text=valid_json)
        if request.url.path == "/bad.json":
            return httpx.Response(200, text='{"schemaVersion": "1.0", "frames": []}')
        return httpx.Response(404, text="missing")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        loaded = download_reference_pose("http://media.local/valid.json", client=client)
        assert len(loaded.frames) == 30
        assert loaded.skeleton == "h36m_17"

        with pytest.raises(ServiceError) as bad_err:
            download_reference_pose("http://media.local/bad.json", client=client)
        assert bad_err.value.body.code == ErrorCode.REFERENCE_POSE_INVALID

        with pytest.raises(ServiceError) as not_found_err:
            download_reference_pose("http://media.local/missing.json", client=client)
        assert not_found_err.value.body.code == ErrorCode.REFERENCE_POSE_INVALID
    finally:
        client.close()

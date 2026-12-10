from __future__ import annotations

import io
import json
import time
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.models.schemas import (
    CreateJobRequest,
    H36M_17_JOINTS,
    JobStage,
    JobStatus,
    Pose3DArtifact,
)


def _build_test_settings(
    tmp_path: Path,
    *,
    ai_mode: str = "mock",
    api_key: str = "test-secret",
    mock_step_delay_ms: int = 0,
    max_queue_size: int = 20,
    public_base_url: str = "",
) -> Settings:
    return Settings(
        ai_mode=ai_mode,
        api_key=api_key,
        public_base_url=public_base_url,
        storage_dir=tmp_path / "data",
        artifact_retention_hours=24.0,
        max_queue_size=max_queue_size,
        mock_step_delay_ms=mock_step_delay_ms,
    )


def _poll_until_terminal(
    client: TestClient, job_id: str, headers: dict[str, str], timeout: float = 5.0
) -> dict:
    deadline = time.time() + timeout
    last_progress = -1
    while time.time() < deadline:
        resp = client.get(f"/v1/jobs/{job_id}", headers=headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["progress"] >= last_progress
        last_progress = data["progress"]
        if data["status"] in {"completed", "failed"}:
            return data
        time.sleep(0.02)
    raise AssertionError(f"Job {job_id} did not finish within {timeout}s")


def test_health_is_unauthenticated_and_matches_contract(tmp_path: Path) -> None:
    app = create_app(_build_test_settings(tmp_path, api_key="secret-key"))
    with TestClient(app) as client:
        resp = client.get("/v1/health")
        assert resp.status_code == 200
        body = resp.json()
        assert body == {
            "status": "ok",
            "mode": "mock",
            "gpuAvailable": False,
            "queuedJobs": 0,
            "runningJobs": 0,
            "version": "0.1.0",
        }


def test_real_mode_without_checkpoints_reports_degraded_503(tmp_path: Path) -> None:
    app = create_app(_build_test_settings(tmp_path, ai_mode="real", api_key="secret-key"))
    with TestClient(app) as client:
        health = client.get("/v1/health")
        assert health.status_code == 503
        assert health.json()["status"] == "degraded"

        create = client.post(
            "/v1/jobs",
            headers={"X-API-Key": "secret-key", "Idempotency-Key": "k-degraded"},
            json={
                "jobType": "reference",
                "inputMode": "monocular",
                "subjectId": "teacher-1",
                "videos": {"leftUrl": "http://192.168.1.20:3000/media/ref.mp4", "rightUrl": None},
            },
        )
        assert create.status_code == 503
        err = create.json()["error"]
        assert err["code"] == "SERVICE_UNAVAILABLE"
        assert err["retryable"] is True


def test_api_key_required_on_jobs_and_artifacts(tmp_path: Path) -> None:
    app = create_app(_build_test_settings(tmp_path, api_key="strict-key"))
    with TestClient(app) as client:
        r1 = client.post(
            "/v1/jobs",
            json={
                "jobType": "reference",
                "inputMode": "monocular",
                "subjectId": "post-1",
                "videos": {"leftUrl": "http://192.168.1.20:3000/media/a.mp4"},
            },
        )
        assert r1.status_code == 401
        assert r1.json()["error"]["code"] == "UNAUTHORIZED"

        r2 = client.get("/v1/jobs/job_missing", headers={"X-API-Key": "wrong"})
        assert r2.status_code == 401
        assert r2.json()["error"]["code"] == "UNAUTHORIZED"

        r3 = client.get("/v1/artifacts/job_missing/pose3d.json")
        assert r3.status_code == 401


@pytest.mark.parametrize(
    "payload",
    [
        # Neither video present
        {
            "jobType": "reference",
            "inputMode": "monocular",
            "subjectId": "s1",
            "videos": {"leftUrl": None, "rightUrl": None},
        },
        # Multiview missing rightUrl
        {
            "jobType": "reference",
            "inputMode": "multiview",
            "subjectId": "s1",
            "videos": {"leftUrl": "http://192.168.1.20:3000/a.mp4", "rightUrl": None},
        },
        # Grading missing referencePoseUrl
        {
            "jobType": "grading",
            "inputMode": "monocular",
            "subjectId": "s1",
            "referencePoseUrl": None,
            "videos": {"leftUrl": "http://192.168.1.20:3000/a.mp4"},
        },
        # Reference must not have referencePoseUrl
        {
            "jobType": "reference",
            "inputMode": "monocular",
            "subjectId": "s1",
            "referencePoseUrl": "http://192.168.1.20:3000/ref.json",
            "videos": {"leftUrl": "http://192.168.1.20:3000/a.mp4"},
        },
        # Windows local path rejected
        {
            "jobType": "reference",
            "inputMode": "monocular",
            "subjectId": "s1",
            "videos": {"leftUrl": r"C:\videos\a.mp4"},
        },
        # targetFps out of range (10..30)
        {
            "jobType": "reference",
            "inputMode": "monocular",
            "subjectId": "s1",
            "videos": {"leftUrl": "http://192.168.1.20:3000/a.mp4"},
            "options": {"targetFps": 60},
        },
    ],
)
def test_create_job_validation_errors(tmp_path: Path, payload: dict) -> None:
    app = create_app(_build_test_settings(tmp_path, api_key="k"))
    with TestClient(app) as client:
        resp = client.post(
            "/v1/jobs",
            headers={"X-API-Key": "k", "Idempotency-Key": "val-key"},
            json=payload,
        )
        assert resp.status_code == 400
        err = resp.json()["error"]
        assert err["code"] == "INVALID_REQUEST"
        assert err["retryable"] is False


def test_reference_job_lifecycle_and_generate_report_flag(tmp_path: Path) -> None:
    app = create_app(_build_test_settings(tmp_path, api_key="k"))
    headers = {"X-API-Key": "k"}

    with TestClient(app) as client:
        # 1) generateReport = True (default)
        r1 = client.post(
            "/v1/jobs",
            headers={**headers, "Idempotency-Key": "ref-1"},
            json={
                "jobType": "reference",
                "inputMode": "monocular",
                "subjectId": "teacher-post-1",
                "videos": {"leftUrl": "http://192.168.1.20:3000/media/teacher.mp4", "rightUrl": None},
                "metadata": {
                    "postId": "teacher-post-1",
                    "exerciseTitle": "Bài mẫu <script>alert(1)</script>",
                    "authorName": "GV Trần B",
                    "unknownExtra": "ignored",
                },
            },
        )
        assert r1.status_code == 202
        created = r1.json()
        assert created["statusUrl"] == f"/v1/jobs/{created['jobId']}"

        done = _poll_until_terminal(client, created["jobId"], headers)
        assert done["status"] == "completed"
        assert done["stage"] == "completed"
        assert done["progress"] == 100
        assert done["score"] is None
        assert done["summaryComment"] is None
        assert done["mistakes"] == []
        assert done["timeline"] == []
        assert done["artifacts"]["pose3dUrl"].endswith("/pose3d.json")
        assert done["artifacts"]["reportHtmlUrl"].endswith("/report.html")
        assert done["artifacts"]["reportZipUrl"].endswith("/report.zip")

        # Validate pose3d.json against strict Pydantic schema
        pose_resp = client.get(done["artifacts"]["pose3dUrl"], headers=headers)
        assert pose_resp.status_code == 200
        pose_model = Pose3DArtifact.model_validate(pose_resp.json())
        assert pose_model.sourceView.value == "left"
        assert pose_model.poseType.value == "3d"
        assert tuple(j.name for j in pose_model.frames[0].joints) == H36M_17_JOINTS

        # Validate XSS escaping & self-contained HTML
        html_resp = client.get(done["artifacts"]["reportHtmlUrl"], headers=headers)
        assert html_resp.status_code == 200
        assert "text/html" in html_resp.headers["content-type"]
        assert "<script>alert(1)</script>" not in html_resp.text
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_resp.text
        assert "http://" not in html_resp.text and "https://" not in html_resp.text

        # 2) generateReport = False -> reportHtmlUrl & reportZipUrl are null and 404
        r2 = client.post(
            "/v1/jobs",
            headers={**headers, "Idempotency-Key": "ref-2"},
            json={
                "jobType": "reference",
                "inputMode": "monocular",
                "subjectId": "teacher-post-2",
                "videos": {"leftUrl": None, "rightUrl": "http://192.168.1.20:3000/media/right.mp4"},
                "options": {"targetFps": 15, "generateReport": False},
            },
        )
        assert r2.status_code == 202
        done2 = _poll_until_terminal(client, r2.json()["jobId"], headers)
        assert done2["status"] == "completed"
        assert done2["artifacts"]["pose3dUrl"] is not None
        assert done2["artifacts"]["reportHtmlUrl"] is None
        assert done2["artifacts"]["reportZipUrl"] is None
        assert client.get(f"/v1/artifacts/{done2['jobId']}/report.html", headers=headers).status_code == 404


def test_grading_job_right_only_artifacts_and_zip_contents(tmp_path: Path) -> None:
    app = create_app(_build_test_settings(tmp_path, api_key="k"))
    headers = {"X-API-Key": "k"}

    with TestClient(app) as client:
        resp = client.post(
            "/v1/jobs",
            headers={**headers, "Idempotency-Key": "grade-1"},
            json={
                "jobType": "grading",
                "inputMode": "monocular",
                "subjectId": "student-post-1",
                "referencePoseUrl": "http://192.168.1.20:3000/media/reference-pose.json",
                "videos": {"leftUrl": None, "rightUrl": "http://192.168.1.20:3000/media/student-right.mp4"},
                "metadata": {
                    "postId": "student-post-1",
                    "courseId": "course-1",
                    "exerciseId": "teacher-post-1",
                    "exerciseTitle": "Động tác mẫu số 1",
                    "authorName": "Nguyễn Văn A",
                },
                "options": {"targetFps": 15, "generateReport": True},
            },
        )
        assert resp.status_code == 202
        done = _poll_until_terminal(client, resp.json()["jobId"], headers)

        assert done["status"] == "completed"
        assert done["jobType"] == "grading"
        assert 0.0 <= done["score"] <= 100.0
        assert done["summaryComment"] is not None
        assert len(done["mistakes"]) >= 1
        assert done["mistakes"][0]["unit"] == "deg"
        assert done["mistakes"][0]["severity"] in {"low", "medium", "high"}
        assert len(done["timeline"]) >= 10

        zip_resp = client.get(done["artifacts"]["reportZipUrl"], headers=headers)
        assert zip_resp.status_code == 200
        assert "application/zip" in zip_resp.headers["content-type"]

        with zipfile.ZipFile(io.BytesIO(zip_resp.content)) as zf:
            names = set(zf.namelist())
            assert {"report.html", "result.json", "pose3d.json"}.issubset(names)
            result_data = json.loads(zf.read("result.json").decode("utf-8"))
            assert result_data["jobId"] == done["jobId"]
            assert result_data["metadata"]["exerciseTitle"] == "Động tác mẫu số 1"
            assert result_data["scoringConfig"]["version"] == "1.0"
            assert result_data["scoringConfig"]["weights"]["jointAngles"] == 0.7
            assert result_data["scoringConfig"]["weights"]["normalizedPositions"] == 0.3


def test_idempotency_replay_and_conflict(tmp_path: Path) -> None:
    app = create_app(_build_test_settings(tmp_path, api_key="k"))
    headers = {"X-API-Key": "k", "Idempotency-Key": "same-key"}
    payload = {
        "jobType": "reference",
        "inputMode": "monocular",
        "subjectId": "post-idem",
        "videos": {"leftUrl": "http://192.168.1.20:3000/media/a.mp4"},
    }

    with TestClient(app) as client:
        r1 = client.post("/v1/jobs", headers=headers, json=payload)
        assert r1.status_code == 202
        r2 = client.post("/v1/jobs", headers=headers, json=payload)
        assert r2.status_code == 202
        assert r2.json()["jobId"] == r1.json()["jobId"]

        different_payload = {**payload, "subjectId": "post-different"}
        r3 = client.post("/v1/jobs", headers=headers, json=different_payload)
        assert r3.status_code == 409
        assert r3.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"


def test_mock_failure_trigger_and_explicit_retry_with_new_key(tmp_path: Path) -> None:
    app = create_app(_build_test_settings(tmp_path, api_key="k"))
    headers = {"X-API-Key": "k"}

    with TestClient(app) as client:
        r1 = client.post(
            "/v1/jobs",
            headers={**headers, "Idempotency-Key": "attempt-1"},
            json={
                "jobType": "grading",
                "inputMode": "monocular",
                "subjectId": "student-fail-no-person",
                "referencePoseUrl": "http://192.168.1.20:3000/media/ref.json",
                "videos": {"leftUrl": "http://192.168.1.20:3000/media/empty.mp4"},
            },
        )
        assert r1.status_code == 202
        failed = _poll_until_terminal(client, r1.json()["jobId"], headers)
        assert failed["status"] == "failed"
        assert failed["stage"] == "failed"
        assert failed["progress"] == 40
        assert failed["error"]["code"] == "NO_PERSON_DETECTED"
        assert failed["error"]["stage"] == "pose2d"
        assert failed["error"]["retryable"] is False

        # Explicit retry uses a NEW Idempotency-Key
        r2 = client.post(
            "/v1/jobs",
            headers={**headers, "Idempotency-Key": "attempt-2"},
            json={
                "jobType": "grading",
                "inputMode": "monocular",
                "subjectId": "student-ok-retry",
                "referencePoseUrl": "http://192.168.1.20:3000/media/ref.json",
                "videos": {"leftUrl": "http://192.168.1.20:3000/media/ok.mp4"},
            },
        )
        assert r2.status_code == 202
        assert r2.json()["jobId"] != failed["jobId"]
        retried = _poll_until_terminal(client, r2.json()["jobId"], headers)
        assert retried["status"] == "completed"


def test_restart_recovers_interrupted_jobs(tmp_path: Path) -> None:
    settings = _build_test_settings(tmp_path, api_key="k")
    app1 = create_app(settings)
    # Manually seed an interrupted in-flight job before lifespan startup
    stored, _ = app1.state.store.create_or_get_job(
        req=CreateJobRequest.model_validate(
            {
                "jobType": "reference",
                "inputMode": "monocular",
                "subjectId": "interrupted-post",
                "videos": {"leftUrl": "http://192.168.1.20:3000/media/a.mp4"},
            }
        ),
        idempotency_key="interrupted-key",
        max_queue_size=10,
    )
    app1.state.store.update_progress(stored.job_id, JobStage.POSE3D, 60)

    # Starting a fresh app instance against the same SQLite store marks it failed
    app2 = create_app(settings)
    with TestClient(app2) as client:
        resp = client.get(f"/v1/jobs/{stored.job_id}", headers={"X-API-Key": "k"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == JobStatus.FAILED.value
        assert body["stage"] == JobStage.FAILED.value
        assert body["progress"] == 60
        assert body["error"]["code"] == "INTERNAL_ERROR"
        assert body["error"]["stage"] == "pose3d"
        assert body["error"]["retryable"] is True

import os
import time
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from app.main import app
from app.media.service import database

client = TestClient(app)


def test_project_create_and_switch() -> None:
    first = client.post("/media/projects", json={"name": "Workflow A"}).json()
    second = client.post("/media/projects", json={"name": "Workflow B"}).json()
    assert first["is_active"] is True
    assert second["is_active"] is True
    switched = client.post(f"/media/projects/{first['id']}/activate")
    assert switched.status_code == 200
    assert client.get("/media/projects").json()[0]["id"] == first["id"]


def test_transcription_without_key_reports_configuration_error(monkeypatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    config = client.get("/media/transcription/config").json()
    assert config["configured"] is False
    assert config["provider"] == "openai"
    assert config["model"] == "whisper-1"
    assert "OPENAI_API_KEY" not in config

    data_dir = Path(os.environ["VIDEO_APP_DATA_DIR"])
    project = database.create_project("Transcription config")
    source = data_dir / f"transcription-config-{uuid4()}.wav"
    source.write_bytes(b"Credential check should fail before reading this file")
    asset = database.create_asset(f"transcription-config:{uuid4()}", source, "audio")
    database.update_metadata(asset["id"], {"has_audio": True, "duration": 1})
    database.link_asset(project["id"], asset["id"])
    started = client.post(f"/media/projects/{project['id']}/assets/{asset['id']}/transcribe")
    assert started.status_code == 200
    job_id = started.json()["job"]["id"]
    _wait_for_status(job_id, "failed")
    saved = database.get_transcript(project["id"], asset["id"])
    assert saved["status"] == "failed"
    assert "Set OPENAI_API_KEY" in saved["error"]
    source.unlink(missing_ok=True)


def test_missing_source_job_reports_failure_and_can_retry() -> None:
    data_dir = Path(os.environ["VIDEO_APP_DATA_DIR"])
    project = database.create_project("Retry workflow")
    source = data_dir / f"retry-{uuid4()}.wav"
    source.write_bytes(b"not used: source is removed to induce an actual missing-file error")
    asset = database.create_asset(f"retry-test:{uuid4()}", source, "audio")
    database.update_metadata(asset["id"], {"has_audio": True, "duration": 1})
    database.link_asset(project["id"], asset["id"])
    job, _ = database.create_or_get_job(project["id"], asset["id"])
    source.unlink()

    from app.media.service import media_service
    media_service._schedule(job["id"])
    _wait_for_status(job["id"], "failed")
    first_failure = database.get_job(job["id"])
    assert first_failure["attempts"] == 1
    assert "missing or unavailable" in first_failure["error"]

    response = client.post(f"/media/jobs/{job['id']}/retry")
    assert response.status_code == 200
    _wait_for_attempt(job["id"], 2)
    retried = database.get_job(job["id"])
    assert retried["status"] == "failed"
    assert retried["attempts"] == 2
    assert "missing or unavailable" in retried["error"]


def _wait_for_status(job_id: str, status: str) -> None:
    for _ in range(100):
        if database.get_job(job_id)["status"] == status:
            return
        time.sleep(0.02)
    raise AssertionError(f"Job did not reach {status}.")


def _wait_for_attempt(job_id: str, attempts: int) -> None:
    for _ in range(100):
        job = database.get_job(job_id)
        if job["attempts"] >= attempts and job["status"] == "failed":
            return
        time.sleep(0.02)
    raise AssertionError(f"Job did not finish retry attempt {attempts}.")

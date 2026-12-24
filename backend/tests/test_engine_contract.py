from fastapi.testclient import TestClient

from app.main import app
from app.media.service import database
from app.media.service import media_service
from app.media.quality import quality_service
from app.storage.database import Database
from uuid import uuid4
import json
import tempfile
import subprocess
import time
from pathlib import Path
import pytest


client = TestClient(app)


def test_uxp_capability_gated_persistent_command_contract() -> None:
    status = client.get("/editing-engine/status")
    assert status.status_code == 200
    assert status.json()["engine"] == "premiere_uxp"

    disconnected = client.post("/editing-engine/commands", json={"operation": "project_info", "parameters": {}})
    assert disconnected.status_code == 503

    heartbeat = client.post(
        "/editing-engine/uxp/heartbeat",
        json={"plugin_id": "com.aivideoautomation.premiere", "instance_id": "test-session", "plugin_version": "0.1.0", "host_version": "25.6.0", "capabilities": ["project_info"]},
    )
    assert heartbeat.status_code == 200
    assert client.get("/editing-engine/status").json()["connected"] is True

    unsupported = client.post("/editing-engine/commands", json={"operation": "sequence_create", "parameters": {"name": "Test"}})
    assert unsupported.status_code == 400

    queued = client.post("/editing-engine/commands", json={"operation": "project_info", "parameters": {"project_id": "project-1"}})
    assert queued.status_code == 200
    command = queued.json()
    assert command["status"] == "queued"

    claimed = client.get("/editing-engine/uxp/commands/next").json()
    assert claimed["id"] == command["id"]
    assert claimed["status"] == "running"

    completed = client.post(
        f"/editing-engine/commands/{command['id']}/result",
        json={"success": True, "message": "Project read confirmed.", "result": {"project_id": "project-1"}},
    )
    assert completed.status_code == 200
    assert completed.json()["status"] == "succeeded"
    assert completed.json()["result"] == {"project_id": "project-1"}
    assert client.get(f"/editing-engine/commands/{command['id']}").json()["status"] == "succeeded"


def test_execution_job_persists_dependency_order_and_confirmed_results() -> None:
    project = database.ensure_default_project()
    request = database.create_editing_request(project["id"], "orchestration contract", [])
    revision = database.create_editing_plan_revision(request["id"])
    first_id, second_id = str(uuid4()), str(uuid4())
    job = database.create_execution_job(revision["id"], revision["revision"], [
        {"id": first_id, "kind": "sequence_create", "parameters": {}, "dependencies": [], "source_refs": []},
        {"id": second_id, "kind": "export", "parameters": {}, "dependencies": [first_id], "source_refs": []},
    ], {"sequence_create", "export"})
    command = database.queue_execution_operation(job["id"], first_id, "sequence_create", {})
    assert command and command["status"] == "queued"
    claimed = database.claim_engine_command()
    assert claimed and claimed["id"] == command["id"]
    assert database.get_execution_job(job["id"])["operations"][0]["status"] == "running"
    database.finish_engine_command(command["id"], True, "Premiere confirmed sequence creation.", {"sequence_id": "test-guid"})
    current = database.get_execution_job(job["id"])
    assert current["operations"][0]["result"] == {"sequence_id": "test-guid"}
    assert database.get_next_execution_operation(job["id"])["id"] == second_id
    assert current["progress"] == 50


def test_quality_review_and_delivery_require_verification_and_human_approval() -> None:
    project = database.ensure_default_project()
    response = client.get(f"/quality/projects/{project['id']}/reports")
    assert response.status_code == 200
    assert isinstance(response.json(), list)
    # The API does not create reports or allow final approval without a confirmed Premiere export.
    invalid = client.post("/quality/jobs/not-a-job/verify")
    assert invalid.status_code == 409


def test_quality_pipeline_verifies_a_real_local_export() -> None:
    from app.media.probe import tool_status
    if not tool_status("ffmpeg")["available"] or not tool_status("ffprobe")["available"]: pytest.skip("FFmpeg/FFprobe unavailable")
    output = database.data_dir / "qc-sample.mp4"
    subprocess.run([tool_status("ffmpeg")["path"], "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=blue:s=320x240:r=24:d=2", "-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(output)], check=True, timeout=60)
    project = database.ensure_default_project()
    request = database.create_editing_request(project["id"], "quality pipeline contract", [])
    revision = database.create_editing_plan_revision(request["id"])
    plan = {"plan_title":"QC test", "source_asset_ids":[], "interpretation":{"target_duration_seconds":2,"aspect_ratio":"4:3"}, "export_settings":{"resolution_width":320,"resolution_height":240,"frame_rate":24,"video_codec":"h264","container":"mp4"}, "segments":[], "global_audio_instructions":"keep audio"}
    database.save_editing_plan_revision(revision["id"], status="completed", plan=plan, validation={"valid":True,"requested_duration_seconds":2,"duration_tolerance_seconds":1})
    assert database.approve_editing_plan_revision(revision["id"])
    operation_id = str(uuid4())
    job = database.create_execution_job(revision["id"], revision["revision"], [{"id":operation_id,"kind":"export","parameters":{},"dependencies":[],"source_refs":[]}], {"export"})
    with database.connect() as db:
        db.execute("UPDATE execution_operations SET status='succeeded',result_json=? WHERE id=?", (json.dumps({"confirmed":True,"output_path":str(output),"size_bytes":output.stat().st_size}), operation_id))
        db.execute("UPDATE execution_jobs SET status='completed',progress=100 WHERE id=?", (job["id"],))
    report = quality_service.start_for_job(job["id"])
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        report = quality_service.get(report["id"])
        if report["status"] in {"completed", "failed"}: break
        time.sleep(0.1)
    assert report["status"] == "completed", report.get("error")
    assert report["metadata"]["width"] == 320
    assert report["metadata"]["has_audio"] is True
    assert len(report["sha256"]) == 64
    assert any(check["name"] == "full_decode" and check["status"] == "passed" for check in report["report"]["checks"])
    output.unlink(missing_ok=True)


def test_uxp_json_preflight_is_allowed() -> None:
    response = client.options(
        "/editing-engine/uxp/heartbeat",
        headers={"Origin":"uxp://plugin", "Access-Control-Request-Method":"POST", "Access-Control-Request-Headers":"content-type"},
    )
    assert response.status_code == 200
    assert response.headers.get("access-control-allow-origin")
    assert "POST" in response.headers.get("access-control-allow-methods", "")


def test_empty_projects_cannot_enqueue_a_plan_without_an_asset_anchor() -> None:
    project = database.create_project("No media")
    with pytest.raises(ValueError, match="Import at least one media"):
        media_service.create_editing_request(project["id"], "Make a video")


def test_backend_restart_fails_active_uxp_operations_without_requeueing() -> None:
    project = database.ensure_default_project()
    request = database.create_editing_request(project["id"], "restart recovery", [])
    revision = database.create_editing_plan_revision(request["id"])
    op_id = str(uuid4())
    job = database.create_execution_job(revision["id"], revision["revision"], [{"id":op_id,"kind":"sequence_create","parameters":{},"dependencies":[],"source_refs":[]}], {"sequence_create"})
    command = database.queue_execution_operation(job["id"], op_id, "sequence_create", {})
    assert command and database.claim_engine_command()["id"] == command["id"]
    recovered = Database(database.data_dir)
    recovered.initialize()
    assert recovered.get_execution_job(job["id"])["status"] == "failed"
    assert recovered.get_execution_job(job["id"])["operations"][0]["status"] == "failed"
    assert recovered.get_engine_command(command["id"])["status"] == "failed"
    assert recovered.claim_engine_command() is None


def test_cep_plugin_heartbeat_and_command_contract() -> None:
    heartbeat = client.post(
        "/editing-engine/plugin/heartbeat",
        json={
            "plugin_id": "com.aivideoautomation.premiere.cep",
            "instance_id": "cep-test-session",
            "plugin_version": "0.1.0",
            "host_version": "23.2.0",
            "bridge_type": "premiere_cep",
            "capabilities": ["project_info", "sequence_list"],
        },
    )
    assert heartbeat.status_code == 200
    assert heartbeat.json()["engine"] == "premiere_cep"
    status = client.get("/editing-engine/status").json()
    assert status["connected"] is True
    assert status["engine"] == "premiere_cep"
    assert "CEP" in status["message"]

    queued = client.post("/editing-engine/commands", json={"operation": "sequence_list", "parameters": {}})
    assert queued.status_code == 200
    command_id = queued.json()["id"]

    claimed = client.get("/editing-engine/plugin/commands/next").json()
    assert claimed["id"] == command_id
    assert claimed["status"] == "running"

    done = client.post(
        f"/editing-engine/commands/{command_id}/result",
        json={"success": True, "message": "Sequences listed.", "result": {"sequences": []}},
    )
    assert done.status_code == 200
    assert done.json()["status"] == "succeeded"

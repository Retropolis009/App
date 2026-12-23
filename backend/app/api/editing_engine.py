from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.engines.base import EngineUnavailable
from app.engines.premiere_uxp import premiere_uxp_engine
from app.engines.compiler import compile_plan
from app.media.service import database

router = APIRouter(prefix="/editing-engine", tags=["editing-engine"])


def _dispatch_next_operation(job_id: str) -> None:
    job = database.get_execution_job(job_id)
    if not job: return
    operation = database.get_next_execution_operation(job_id)
    if not operation: return
    status = premiere_uxp_engine.status()
    if not status["connected"]:
        raise EngineUnavailable("Premiere UXP disconnected before the next operation.")
    linked_project = database.get_premiere_project_link(job["project_id"])
    if not linked_project or linked_project["premiere_project_guid"] != status.get("project_guid"):
        raise ValueError("The active Premiere project no longer matches this app project's saved Premiere link; execution stopped before the next operation.")
    if operation["kind"] not in status.get("capabilities", []):
        raise ValueError(f"Premiere capability '{operation['kind']}' is no longer available.")
    parameters = dict(operation["parameters"])
    parameters["execution_job_id"] = job_id
    parameters["operation_id"] = operation["id"]
    if operation["kind"] == "media_import":
        asset = database.get_asset(parameters["asset_id"])
        if not asset or not Path(asset["original_path"]).is_file():
            raise ValueError(f"Source media is missing or inaccessible: {asset['original_path'] if asset else parameters['asset_id']}")
        parameters.update(premiere_project_id=status.get("project_guid"), source_path=asset["original_path"])
    elif operation["kind"] == "sequence_create":
        parameters.update(premiere_project_id=status.get("project_guid"), name=f"AI Edit {job['id'][:8]} — {parameters.get('title', 'Plan')}")
    elif operation["kind"] == "clip_place":
        asset = database.get_asset(parameters["source_asset_id"])
        if not asset or not Path(asset["original_path"]).is_file():
            raise ValueError(f"Source media is missing or inaccessible: {asset['original_path'] if asset else parameters['source_asset_id']}")
        sequence_result = next((op["result"] for op in job["operations"] if op["kind"] == "sequence_create" and op["result"]), None)
        if not sequence_result or not sequence_result.get("sequence_id"):
            raise ValueError("Premiere sequence creation did not return a sequence identifier.")
        parameters.update(premiere_project_id=status.get("project_guid"), source_path=asset["original_path"], sequence_id=sequence_result["sequence_id"])
    elif operation["kind"] == "export":
        sequence_result = next((op["result"] for op in job["operations"] if op["kind"] == "sequence_create" and op["result"]), None)
        if not sequence_result or not sequence_result.get("sequence_id"):
            raise ValueError("Premiere sequence creation did not return a sequence identifier for export.")
        parameters.update(premiere_project_id=status.get("project_guid"), sequence_id=sequence_result["sequence_id"])
    if not database.queue_execution_operation(job_id, operation["id"], operation["kind"], parameters):
        raise ValueError("Operation dependencies changed before dispatch; execution stopped safely.")


def _fail_execution(job_id: str, error: str) -> None:
    from app.storage.database import utc_now
    now = utc_now()
    with database.connect() as db:
        current = db.execute("SELECT id FROM execution_operations WHERE job_id=? AND status='queued' ORDER BY ordinal LIMIT 1", (job_id,)).fetchone()
        if current: db.execute("UPDATE execution_operations SET status='failed',error=?,updated_at=? WHERE id=?", (error[:1000], now, current["id"]))
        db.execute("UPDATE execution_operations SET status='blocked',error='Blocked because an earlier operation failed.',updated_at=? WHERE job_id=? AND status='queued'", (now, job_id))
        db.execute("UPDATE execution_jobs SET status='failed',error=?,finished_at=?,updated_at=? WHERE id=?", (error[:1000], now, now, job_id))


def _start_execution(revision_id: str) -> dict[str, object]:
    revision = database.get_editing_plan_revision(revision_id)
    if not revision: raise HTTPException(404, "Editing plan revision not found.")
    context = database.get_execution_plan_context(revision_id)
    if not context: raise HTTPException(404, "Editing plan request not found.")
    if revision.get("approval_status") != "approved" or revision.get("status") != "completed" or not (revision.get("validation") or {}).get("valid") or not revision.get("plan"):
        raise HTTPException(409, "Only approved, validated plan revisions can be submitted.")
    if revision["plan"].get("project_id") != context["project_id"]:
        raise HTTPException(409, "The editing plan project ID does not match its saved project request.")
    engine_status = premiere_uxp_engine.status()
    if not engine_status["connected"]: raise HTTPException(503, "Premiere UXP is disconnected.")
    linked_project = database.get_premiere_project_link(context["project_id"])
    if not linked_project or linked_project["premiere_project_guid"] != engine_status.get("project_guid"):
        raise HTTPException(409, "Link this app project to the currently active Premiere project before execution.")
    source_ids = set(revision["plan"].get("source_asset_ids", []))
    source_ids.update(segment.get("source_asset_id") for segment in revision["plan"].get("segments", []) if segment.get("source_asset_id"))
    authorized = {str(path).replace("\\", "/").casefold() for path in engine_status.get("authorized_media_paths", [])}
    for asset_id in source_ids:
        asset = database.get_asset(asset_id)
        if not asset or not database.project_has_asset(context["project_id"], asset_id) or not Path(asset["original_path"]).is_file():
            raise HTTPException(409, f"Plan source asset is missing or is not linked to this project: {asset_id}")
        if str(asset["original_path"]).replace("\\", "/").casefold() not in authorized:
            raise HTTPException(409, f"Authorize this source in the Premiere UXP panel before execution: {asset['filename']}")
    supported = {kind for kind in ("media_import", "sequence_create", "clip_place", "export") if kind in engine_status.get("capabilities", [])}
    operations = compile_plan(revision["plan"])
    job = database.create_execution_job(revision_id, revision["revision"], operations, supported)
    job["readiness"] = {"ready": job["status"] == "queued", "reason": job.get("error") or "Supported operations will run in dependency order. Unsupported operations remain blocked.", "supported_operations": sorted(supported)}
    if job["status"] == "queued":
        try: _dispatch_next_operation(job["id"])
        except (ValueError, EngineUnavailable) as error:
            _fail_execution(job["id"], str(error))
        job = database.get_execution_job(job["id"]) or job
        job["readiness"] = {"ready": job["status"] == "executing", "reason": job.get("error") or "Execution dispatched to Premiere UXP.", "supported_operations": sorted(supported)}
    return job


class HeartbeatRequest(BaseModel):
    plugin_id: str = Field(default="com.aivideoautomation.premiere", min_length=1, max_length=100)
    instance_id: str = Field(min_length=1, max_length=100)
    project_guid: str | None = Field(default=None, max_length=100)
    project_name: str | None = Field(default=None, max_length=200)
    plugin_version: str = Field(min_length=1, max_length=40)
    host_version: str = Field(min_length=1, max_length=40)
    capabilities: list[str] = Field(default_factory=list, max_length=100)
    authorized_media_paths: list[str] = Field(default_factory=list, max_length=1000)


class CommandRequest(BaseModel):
    operation: str = Field(min_length=1, max_length=80, pattern=r"^[a-z][a-z0-9_]*$")
    parameters: dict[str, object] = Field(default_factory=dict)


class CommandResultRequest(BaseModel):
    success: bool
    message: str = Field(min_length=1, max_length=1000)
    result: dict[str, object] | None = None


class CommandProgressRequest(BaseModel):
    progress: int = Field(ge=0, le=100)
    message: str = Field(min_length=1, max_length=300)


@router.get("/status")
def status() -> dict[str, object]:
    return premiere_uxp_engine.status()


@router.get("/projects/{project_id}/premiere-link")
def premiere_link(project_id: str) -> dict[str, object] | None:
    if not database.get_project(project_id): raise HTTPException(404, "Project not found.")
    return database.get_premiere_project_link(project_id)


@router.post("/projects/{project_id}/premiere-link")
def link_current_premiere_project(project_id: str) -> dict[str, object]:
    if not database.get_project(project_id): raise HTTPException(404, "Project not found.")
    engine = premiere_uxp_engine.status()
    if not engine["connected"] or not engine.get("project_guid"):
        raise HTTPException(503, "Connect Premiere UXP with an open project before linking.")
    return database.set_premiere_project_link(project_id, str(engine["project_guid"]), str(engine.get("project_name") or "Untitled Premiere project"))


@router.post("/uxp/heartbeat")
def heartbeat(body: HeartbeatRequest) -> dict[str, object]:
    return premiere_uxp_engine.heartbeat(body.plugin_version, body.host_version, body.capabilities, body.plugin_id, body.instance_id, body.project_guid, body.project_name, body.authorized_media_paths)


@router.post("/plans/{revision_id}/execute")
def execute_plan(revision_id: str) -> dict[str, object]:
    try: return _start_execution(revision_id)
    except (ValueError, EngineUnavailable) as error: raise HTTPException(409, str(error)) from error


@router.get("/projects/{project_id}/jobs")
def execution_jobs(project_id: str) -> list[dict[str, object]]:
    return [{**job, "readiness": {"ready": job["status"] == "executing", "reason": job.get("error") or "Unsupported operations remain blocked; supported operations execute in dependency order."}} for job in database.list_execution_jobs(project_id)]


@router.post("/jobs/{job_id}/cancel")
def cancel_execution(job_id: str) -> dict[str, object]:
    job = database.get_execution_job(job_id)
    if not job: raise HTTPException(404, "Execution job not found.")
    if job["status"] in {"completed", "failed", "cancelled"}: raise HTTPException(409, "This execution job is already finished.")
    if any(op["status"] == "running" for op in job["operations"]): raise HTTPException(409, "Premiere is modifying the project. Cancellation is not safe during this operation.")
    from app.storage.database import utc_now
    with database.connect() as db:
        db.execute("UPDATE engine_commands SET status='failed',message='Execution cancelled before Premiere claimed this operation.',finished_at=?,updated_at=? WHERE execution_job_id=? AND status='queued'", (utc_now(), utc_now(), job_id))
        db.execute("UPDATE execution_operations SET status='cancelled',error='Execution cancelled before dispatch.',updated_at=? WHERE job_id=? AND status='queued'", (utc_now(), job_id))
        db.execute("UPDATE execution_jobs SET status='cancelled',finished_at=?,updated_at=? WHERE id=?", (utc_now(), utc_now(), job_id))
    return database.get_execution_job(job_id) or {}


@router.post("/jobs/{job_id}/retry")
def retry_execution(job_id: str) -> dict[str, object]:
    job = database.get_execution_job(job_id)
    if not job: raise HTTPException(404, "Execution job not found.")
    if job["status"] not in {"failed", "cancelled"}: raise HTTPException(409, "Only failed or cancelled jobs may be retried.")
    if any(op["status"] == "running" for op in job["operations"]): raise HTTPException(409, "An operation with an uncertain result cannot be retried automatically.")
    raise HTTPException(409, "Retry is blocked until required Premiere operation support is confirmed.")


@router.post("/jobs/{job_id}/approve")
def approve_export(job_id: str) -> dict[str, object]:
    job = database.get_execution_job(job_id)
    if not job: raise HTTPException(404, "Execution job not found.")
    if job["status"] != "completed": raise HTTPException(409, "Only a completed execution can be approved.")
    with database.connect() as db: quality = db.execute("SELECT verified,approval_status FROM quality_reports WHERE execution_job_id=?", (job_id,)).fetchone()
    if not quality or not quality["verified"] or quality["approval_status"] != "approved": raise HTTPException(409, "Complete technical verification and approve the quality report before final export approval.")
    exported = next((op.get("result") for op in job["operations"] if op["kind"] == "export"), None)
    if not exported or not exported.get("confirmed") or not exported.get("output_path") or int(exported.get("size_bytes", 0)) <= 0:
        raise HTTPException(409, "A Premiere-confirmed export is required before approval.")
    from app.storage.database import utc_now
    with database.connect() as db: db.execute("UPDATE execution_jobs SET final_approval_status='approved',updated_at=? WHERE id=?", (utc_now(), job_id))
    return database.get_execution_job(job_id) or {}


@router.post("/commands")
def submit_command(body: CommandRequest) -> dict[str, object]:
    try:
        return premiere_uxp_engine.submit(body.operation, body.parameters)
    except EngineUnavailable as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@router.get("/uxp/commands/next")
def next_command() -> dict[str, object] | None:
    return premiere_uxp_engine.claim_next()


@router.post("/commands/{command_id}/result")
def command_result(command_id: str, body: CommandResultRequest) -> dict[str, object]:
    try:
        command = premiere_uxp_engine.complete(command_id, body.success, body.message, body.result)
        if command.get("execution_job_id") and body.success:
            try: _dispatch_next_operation(command["execution_job_id"])
            except (ValueError, EngineUnavailable) as error:
                _fail_execution(command["execution_job_id"], str(error))
            completed_job = database.get_execution_job(command["execution_job_id"])
            if completed_job and completed_job["status"] == "completed":
                from app.media.quality import quality_service
                try: quality_service.start_for_job(completed_job["id"])
                except ValueError: pass
        return database.get_engine_command(command_id) or command
    except KeyError as error:
        raise HTTPException(status_code=404, detail="Editing command not found.") from error


@router.post("/commands/{command_id}/progress")
def command_progress(command_id: str, body: CommandProgressRequest) -> dict[str, object]:
    command = premiere_uxp_engine.report_progress(command_id, body.progress, body.message)
    if command is None: raise HTTPException(status_code=404, detail="Active editing command not found.")
    return command


@router.get("/commands/{command_id}")
def command_status(command_id: str) -> dict[str, object]:
    command = premiere_uxp_engine.get_command(command_id)
    if command is None:
        raise HTTPException(status_code=404, detail="Editing command not found.")
    return command

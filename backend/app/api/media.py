from pathlib import Path
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.media.probe import tool_status
from app.media.service import database, media_service

router = APIRouter(prefix="/media", tags=["media"])

class ProjectRequest(BaseModel): name: str = Field(min_length=1, max_length=120)
class ImportRequest(BaseModel): paths: list[str] = Field(min_length=1, max_length=500)
class EditingPlanRequest(BaseModel): instruction: str = Field(min_length=5, max_length=12000); asset_ids: list[str] | None = Field(default=None, max_length=200)
class EditingPlanRevisionRequest(BaseModel): instruction: str = Field(min_length=3, max_length=4000)

def _with_transcript_evidence(request: dict):
    for revision in request.get("revisions", []):
        plan = revision.get("plan")
        if not plan:
            continue
        for segment in plan.get("segments", []):
            evidence = []
            for ref_id in segment.get("transcript_refs", []):
                try:
                    _, asset_id, kind, raw_index = ref_id.split(":", 3)
                    transcript = database.get_transcript(request["project_id"], asset_id)
                    records = (transcript or {}).get("segments", []) if kind == "segment" else (transcript or {}).get("words", [])
                    item = records[int(raw_index)]
                    evidence.append({"ref_id": ref_id, "text": item.get("text", item.get("word", "")), "speaker_id": item.get("speaker_id"), "start_seconds": item.get("start_seconds"), "end_seconds": item.get("end_seconds")})
                except (ValueError, IndexError, KeyError):
                    continue
            segment["transcript_evidence"] = evidence
            visual_evidence = []
            b_roll_refs = [placement.get("visual_scene_ref") for placement in segment.get("b_roll_placements", [])]
            for ref_id in segment.get("visual_scene_refs", []) + b_roll_refs:
                try:
                    _, asset_id, scene_index = ref_id.split(":", 2)
                    analysis = database.get_visual_analysis(request["project_id"], asset_id)
                    scene = next(item for item in (analysis or {}).get("scenes", []) if str(item.get("scene_index")) == scene_index)
                    source = database.get_asset(asset_id)
                    visual_evidence.append({"ref_id": ref_id, "filename": source["filename"] if source else asset_id, "description": scene.get("description", ""), "start_seconds": scene.get("start_seconds", 0), "end_seconds": scene.get("end_seconds", 0), "frame_timestamp_seconds": scene.get("frame_timestamp_seconds", 0), "b_roll": ref_id in b_roll_refs})
                except (ValueError, StopIteration, KeyError):
                    continue
            segment["visual_evidence"] = visual_evidence
    return request

@router.get("/projects")
def projects(): return database.list_projects()

@router.get("/tools")
def media_tools(): return {"ffmpeg": tool_status("ffmpeg"), "ffprobe": tool_status("ffprobe")}

@router.get("/transcription/config")
def transcription_config(): return media_service.transcription_configuration()

@router.get("/visual/config")
def visual_config(): return media_service.visual_configuration()

@router.get("/editing-plan/config")
def editing_plan_config(): return media_service.editing_plan_configuration()

@router.post("/projects")
def create_project(body: ProjectRequest): return database.create_project(body.name)

@router.post("/projects/{project_id}/activate")
def activate_project(project_id: str):
    if not database.activate_project(project_id): raise HTTPException(404, "Project not found.")
    return database.get_project(project_id)

@router.get("/projects/{project_id}/assets")
def assets(project_id: str):
    if not database.get_project(project_id): raise HTTPException(404, "Project not found.")
    return database.list_media(project_id)

@router.get("/projects/{project_id}/assets/{asset_id}/transcript")
def transcript(project_id: str, asset_id: str):
    if not database.get_project(project_id) or not database.project_has_asset(project_id, asset_id):
        raise HTTPException(404, "Media asset was not found in this project.")
    return database.get_transcript(project_id, asset_id)

@router.get("/projects/{project_id}/assets/{asset_id}/visual-analysis")
def visual_analysis(project_id: str, asset_id: str):
    if not database.get_project(project_id) or not database.project_has_asset(project_id, asset_id):
        raise HTTPException(404, "Media asset was not found in this project.")
    return database.get_visual_analysis(project_id, asset_id)

@router.post("/projects/{project_id}/assets/{asset_id}/visual-analysis")
def start_visual_analysis(project_id: str, asset_id: str):
    try:
        return media_service.start_visual_analysis(project_id, asset_id)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e

@router.get("/projects/{project_id}/visual-search")
def visual_search(project_id: str, q: str = Query(min_length=1, max_length=200)):
    if not database.get_project(project_id): raise HTTPException(404, "Project not found.")
    return database.search_visual_analyses(project_id, q)

@router.get("/projects/{project_id}/editing-requests")
def editing_requests(project_id: str):
    if not database.get_project(project_id): raise HTTPException(404, "Project not found.")
    return [_with_transcript_evidence(request) for request in database.list_editing_requests(project_id)]

@router.post("/projects/{project_id}/editing-requests")
def create_editing_request(project_id: str, body: EditingPlanRequest):
    try:
        result = media_service.create_editing_request(project_id, body.instruction, body.asset_ids)
        result["request"] = _with_transcript_evidence(result["request"])
        return result
    except ValueError as e:
        raise HTTPException(422, str(e)) from e

@router.get("/projects/{project_id}/editing-requests/{request_id}")
def editing_request_detail(project_id: str, request_id: str):
    request = database.get_editing_request(request_id)
    if not request or request["project_id"] != project_id: raise HTTPException(404, "Editing request was not found in this project.")
    return _with_transcript_evidence(request)

@router.post("/projects/{project_id}/editing-requests/{request_id}/revisions")
def revise_editing_request(project_id: str, request_id: str, body: EditingPlanRevisionRequest):
    try:
        return media_service.revise_editing_request(project_id, request_id, body.instruction)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e

@router.post("/projects/{project_id}/editing-requests/{request_id}/revisions/{revision_id}/approve")
def approve_editing_plan(project_id: str, request_id: str, revision_id: str):
    try:
        return media_service.approve_editing_plan(project_id, request_id, revision_id)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e

@router.post("/projects/{project_id}/assets/{asset_id}/transcribe")
def start_transcription(project_id: str, asset_id: str):
    try:
        return media_service.start_transcription(project_id, asset_id)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e

@router.post("/projects/{project_id}/import")
def import_media(project_id: str, body: ImportRequest):
    try: return media_service.import_paths(project_id, body.paths)
    except ValueError as e: raise HTTPException(404, str(e)) from e

@router.get("/projects/{project_id}/jobs")
def jobs(project_id: str): return database.list_jobs(project_id)

@router.post("/jobs/{job_id}/retry")
def retry(job_id: str):
    if not media_service.retry(job_id): raise HTTPException(409, "This job is not retryable.")
    return database.get_job(job_id)

@router.get("/assets/{asset_id}/thumbnail")
def thumbnail(asset_id: str):
    asset = database.get_asset(asset_id)
    path = Path(asset["thumbnail_path"]) if asset and asset.get("thumbnail_path") else None
    if not path or not path.is_file(): raise HTTPException(404, "Thumbnail unavailable.")
    return FileResponse(path, media_type="image/jpeg")

@router.get("/projects/{project_id}/assets/{asset_id}/visual-frames/{scene_index}")
def visual_frame(project_id: str, asset_id: str, scene_index: int):
    if not database.get_project(project_id) or not database.project_has_asset(project_id, asset_id):
        raise HTTPException(404, "Media asset was not found in this project.")
    analysis = database.get_visual_analysis(project_id, asset_id)
    if not analysis: raise HTTPException(404, "Visual analysis unavailable.")
    scene = next((item for item in analysis["scenes"] if item.get("scene_index") == scene_index), None)
    path = Path(scene["frame_path"]) if scene and scene.get("frame_path") else None
    if not path or not path.is_file(): raise HTTPException(404, "Scene frame unavailable.")
    resolved = path.resolve()
    allowed_roots = (media_service.thumbnails.resolve(), (media_service.analysis_dir / asset_id / "keyframes").resolve())
    if not any(resolved == root or root in resolved.parents for root in allowed_roots):
        raise HTTPException(404, "Scene frame unavailable.")
    return FileResponse(path, media_type="image/jpeg")

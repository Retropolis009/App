from pathlib import Path
import math
import logging
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.config import START_FRESH_ON_LAUNCH
from app.media.probe import tool_status
from app.media.editing_plan_provider import EditingPlanError, OpenAIEditingPlanProvider
from app.media.service import database, media_service
from app.media.sync import analyze_sync
from app.media.transcription_pipeline import transcript_to_srt
from app.media.reel_renderer import detect_face_crop_percent

router = APIRouter(prefix="/media", tags=["media"])
logger = logging.getLogger(__name__)

class ProjectRequest(BaseModel): name: str = Field(min_length=1, max_length=120)
class ImportRequest(BaseModel): paths: list[str] = Field(min_length=1, max_length=500)
class EditingPlanRequest(BaseModel): instruction: str = Field(min_length=5, max_length=12000); asset_ids: list[str] | None = Field(default=None, max_length=200)
class EditingPlanRevisionRequest(BaseModel): instruction: str = Field(min_length=3, max_length=4000)
class SyncRequest(BaseModel): asset_ids: list[str] = Field(min_length=2, max_length=100); master_asset_id: str | None = None; max_search_seconds: float = Field(default=90, ge=5, le=600); correct_drift: bool = False
class SyncOverrideRequest(BaseModel): asset_id: str; offset_seconds: float = Field(ge=-86400, le=86400)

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

@router.get("/workspace/config")
def workspace_config(): return {"start_fresh_on_launch": START_FRESH_ON_LAUNCH}

@router.post("/workspace/reset")
def reset_workspace():
    protected_sources = database.reset_workspace()
    media_service.clear_generated_workspace_cache(protected_sources)
    project = database.ensure_default_project()
    return {"project": project, "projects": database.list_projects()}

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

@router.delete("/projects/{project_id}/assets/{asset_id}")
def remove_project_asset(project_id: str, asset_id: str):
    if not database.get_project(project_id): raise HTTPException(404, "Project not found.")
    try:
        if not database.remove_project_asset(project_id, asset_id): raise HTTPException(404, "Media was not found in this project.")
    except RuntimeError as error:
        raise HTTPException(409, str(error)) from error
    media_service.get_sync(project_id)
    return {"removed": True, "asset_id": asset_id, "source_file_preserved": True}

@router.get("/projects/{project_id}/sync")
def project_sync(project_id: str):
    if not database.get_project(project_id): raise HTTPException(404, "Project not found.")
    return media_service.get_sync(project_id)

@router.get("/projects/{project_id}/usage")
def project_usage(project_id: str):
    if not database.get_project(project_id): raise HTTPException(404, "Project not found.")
    return media_service.usage_summary(project_id)

@router.post("/projects/{project_id}/sync")
def sync_project(project_id: str, body: SyncRequest):
    if not database.get_project(project_id): raise HTTPException(404, "Project not found.")
    assets = database.list_media(project_id)
    by_id = {asset["id"]: asset for asset in assets}
    requested_ids = list(dict.fromkeys([*body.asset_ids, *([body.master_asset_id] if body.master_asset_id else [])]))
    if any(asset_id not in by_id for asset_id in requested_ids): raise HTTPException(422, "All sync assets must belong to this project.")
    if body.master_asset_id and not (by_id[body.master_asset_id].get("metadata") or {}).get("has_audio"):
        raise HTTPException(422, "Choose a master audio asset with an audio track from this project.")
    selected = [by_id[asset_id] for asset_id in requested_ids]
    try:
        audio_ids = {asset["id"] for asset in selected if (asset.get("metadata") or {}).get("has_audio")}
        pending_audio = [job["filename"] for job in database.list_jobs(project_id)
                         if job["asset_id"] in audio_ids
                         and job["status"] in {"queued", "running", "processing"}
                         and (job.get("stage") in {"Audio extraction", "Preparing extracted audio", "queued"}
                              or database.get_analysis_results(job["asset_id"]).get("audio_extraction", {}).get("status") != "complete")]
        if pending_audio:
            names = ", ".join(dict.fromkeys(pending_audio))
            raise HTTPException(409, f"Audio is still being extracted for {names}. Wait for media processing to finish, then analyze sync again.")
        master_id = body.master_asset_id
        if master_id is None:
            # Deterministic automatic choice: prefer an audio-only recorder, then longest 48 kHz source.
            from app.media.sync import _probe
            candidates = []
            for asset in selected:
                meta = _probe(Path(asset["original_path"]))
                if meta.get("has_audio"):
                    candidates.append((asset["media_kind"] != "audio", meta.get("audio_sample_rate_hz") != 48000, -float(meta.get("duration") or 0), asset["id"]))
            if not candidates: raise HTTPException(422, "No sync source contains audio.")
            master_id = min(candidates)[-1]
        result = analyze_sync(selected, master_id, max_search_seconds=body.max_search_seconds, cache_dir=media_service.sync_dir / "audio-cache", correct_drift=body.correct_drift)
        media_service.save_sync(project_id, result)
        return result
    except HTTPException:
        raise
    except (ValueError, RuntimeError, ModuleNotFoundError) as error:
        raise HTTPException(422, str(error)) from error
    except Exception as error:
        logger.exception("Unexpected sync analysis failure for project %s", project_id)
        detail = str(error).strip() or "No additional details were provided."
        raise HTTPException(500, f"Sync analysis failed ({type(error).__name__}): {detail}") from error

@router.post("/projects/{project_id}/sync/override")
def override_sync(project_id: str, body: SyncOverrideRequest):
    if not database.get_project(project_id): raise HTTPException(404, "Project not found.")
    if not database.project_has_asset(project_id, body.asset_id): raise HTTPException(404, "Sync asset was not found in this project.")
    result = media_service.get_sync(project_id)
    if not result: raise HTTPException(409, "Run sync analysis before adding an offset override.")
    clip = next((item for item in result["clips"] if item["asset_id"] == body.asset_id), None)
    if clip is None: raise HTTPException(404, "Asset is not part of the saved sync analysis.")
    fps = clip.get("average_fps") or clip.get("nominal_fps") or 0
    clip.update({"offset_seconds": body.offset_seconds, "offset_ms": body.offset_seconds * 1000, "offset_frames": body.offset_seconds * fps, "confidence": 1.0, "manual_review_required": False, "manual_override": True})
    media_service.save_sync(project_id, result)
    return result

@router.get("/projects/{project_id}/assets/{asset_id}/transcript")
def transcript(project_id: str, asset_id: str):
    if not database.get_project(project_id) or not database.project_has_asset(project_id, asset_id):
        raise HTTPException(404, "Media asset was not found in this project.")
    return database.get_transcript(project_id, asset_id)

@router.get("/projects/{project_id}/assets/{asset_id}/transcript.srt")
def transcript_srt(project_id: str, asset_id: str):
    if not database.get_project(project_id) or not database.project_has_asset(project_id, asset_id):
        raise HTTPException(404, "Media asset was not found in this project.")
    record = database.get_transcript(project_id, asset_id)
    if not record or record.get("status") != "completed":
        raise HTTPException(409, "Complete the transcript before exporting subtitles.")
    content = transcript_to_srt(record.get("segments") or [])
    if not content:
        raise HTTPException(409, "This transcript has no valid timed segments to export.")
    asset = database.get_asset(asset_id) or {}
    filename = Path(asset.get("filename") or "transcript").stem + ".srt"
    return {"filename": filename, "content": content, "encoding": "UTF-8"}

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
        if not OpenAIEditingPlanProvider().configured:
            raise HTTPException(400, "No OpenAI API key is configured. Set OPENAI_API_KEY and restart, or use Build & conform rough cut for offline editing.")
        result = media_service.create_editing_request(project_id, body.instruction, body.asset_ids)
        result["request"] = _with_transcript_evidence(result["request"])
        return result
    except HTTPException:
        raise
    except EditingPlanError as e:
        message = str(e)
        status = 402 if any(token in message.casefold() for token in ("credit", "quota", "billing", "usage limit", "insufficient_quota")) else 400
        raise HTTPException(status, message) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e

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
def start_transcription(project_id: str, asset_id: str, mode: str = Query(default="single_track", pattern="^(multi_track|single_track)$"), task: str = Query(default="transcribe", pattern="^(transcribe|translate)$")):
    try:
        return media_service.start_transcription(project_id, asset_id, mode, task)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e

@router.post("/projects/{project_id}/import")
def import_media(project_id: str, body: ImportRequest):
    try: return media_service.import_paths(project_id, body.paths)
    except ValueError as e: raise HTTPException(404, str(e)) from e

@router.get("/projects/{project_id}/jobs")
def jobs(project_id: str): return database.list_jobs(project_id)

@router.delete("/projects/{project_id}/jobs/{job_id}")
def remove_finished_job(project_id: str, job_id: str):
    if not database.get_project(project_id): raise HTTPException(404, "Project not found.")
    job = database.get_job(job_id)
    if not job or job.get("project_id") != project_id: raise HTTPException(404, "Job was not found in this project.")
    if job["status"] not in {"failed", "partial", "succeeded", "completed", "cancelled"}: raise HTTPException(409, "Only finished jobs can be removed.")
    if not database.delete_terminal_job(project_id, job_id): raise HTTPException(409, "This job changed state and can no longer be removed.")
    return {"removed": True, "job_id": job_id, "media_preserved": True}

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

@router.get("/projects/{project_id}/assets/{asset_id}/face-crop")
def face_crop_preview(project_id: str, asset_id: str, aspect_ratio: str = Query("9:16"), start_s: float = Query(0, ge=0), end_s: float | None = Query(None, gt=0)):
    if aspect_ratio not in {"9:16", "1:1"}:
        raise HTTPException(422, "Face-centered crop preview supports 9:16 or 1:1 output.")
    asset = database.get_asset(asset_id)
    if not database.get_project(project_id) or not asset or not database.project_has_asset(project_id, asset_id):
        raise HTTPException(404, "Video clip was not found in this project.")
    if asset.get("media_kind") != "video":
        raise HTTPException(422, "Face-centered crop preview needs a video clip.")
    crop_x_percent = detect_face_crop_percent(Path(asset["original_path"]), aspect_ratio, start_s, end_s)
    return {"crop_x_percent": crop_x_percent, "detected": crop_x_percent is not None}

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

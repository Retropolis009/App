from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.engines.base import EngineUnavailable
from app.engines.premiere_uxp import premiere_uxp_engine
from app.engines.compiler import compile_plan
from app.media.service import database, media_service
from app.media.editing_plan_schema import EditingPlan
from app.media.analysis import detect_silence
from app.media.podcast_switch import switch_shots
from app.media.speakers import alternating_speaker_windows, detect_speaker_windows

router = APIRouter(prefix="/editing-engine", tags=["editing-engine"])


def _dispatch_next_operation(job_id: str) -> None:
    job = database.get_execution_job(job_id)
    if not job: return
    operation = database.get_next_execution_operation(job_id)
    if not operation: return
    status = premiere_uxp_engine.status()
    if not status["connected"]:
        raise EngineUnavailable("Premiere panel disconnected before the next operation.")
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
        source_path = parameters.get("normalized_audio_path") or asset["original_path"]
        if not Path(source_path).is_file():
            raise ValueError(f"Normalized sync audio is missing or inaccessible: {source_path}")
        parameters.update(premiere_project_id=status.get("project_guid"), source_path=source_path)
    elif operation["kind"] == "sequence_create":
        parameters.update(premiere_project_id=status.get("project_guid"), name=f"AI Edit {job['id'][:8]} — {parameters.get('title', 'Plan')}")
        primary_asset_id = parameters.get("primary_camera_asset_id")
        primary_asset = database.get_asset(primary_asset_id) if primary_asset_id else None
        if not primary_asset or not Path(primary_asset["original_path"]).is_file():
            raise ValueError("Premiere cannot create a footage-matched sequence because the plan has no accessible primary camera clip.")
        parameters.update(primary_camera_source_path=primary_asset["original_path"])
    elif operation["kind"] == "clip_place":
        asset = database.get_asset(parameters["source_asset_id"])
        if not asset or not Path(asset["original_path"]).is_file():
            raise ValueError(f"Source media is missing or inaccessible: {asset['original_path'] if asset else parameters['source_asset_id']}")
        sequence_result = next((op["result"] for op in job["operations"] if op["kind"] == "sequence_create" and op["result"]), None)
        sequence_id = (sequence_result or {}).get("sequence_id") or parameters.get("sequence_id") or status.get("active_sequence_id")
        if not sequence_id:
            raise ValueError("Premiere has no active sequence. Create or activate a sequence, then retry execution.")
        source_path = parameters.get("normalized_audio_path") if parameters.get("sync_master_audio") else None
        source_path = source_path if source_path and Path(source_path).is_file() else asset["original_path"]
        parameters.update(premiere_project_id=status.get("project_guid"), source_path=source_path, sequence_id=sequence_id, source_width=(asset.get("metadata") or {}).get("width"), source_height=(asset.get("metadata") or {}).get("height"))
        master_asset = database.get_asset(parameters.get("master_audio_asset_id")) if parameters.get("clear_master_audio_before_video") else None
        if master_asset and Path(master_asset["original_path"]).is_file():
            saved_sync = media_service.get_sync(job["project_id"]) or {}
            master_sync = next((row for row in saved_sync.get("clips", []) if row.get("asset_id") == master_asset["id"]), {})
            normalized_master = master_sync.get("drift_corrected_audio_path") or master_sync.get("normalized_audio_path")
            parameters["master_audio_source_path"] = normalized_master if normalized_master and Path(normalized_master).is_file() else master_asset["original_path"]
    elif operation["kind"] == "export":
        sequence_result = next((op["result"] for op in job["operations"] if op["kind"] == "sequence_create" and op["result"]), None)
        sequence_id = (sequence_result or {}).get("sequence_id") or parameters.get("sequence_id") or status.get("active_sequence_id")
        if not sequence_id:
            raise ValueError("Premiere has no active sequence to export.")
        parameters.update(premiere_project_id=status.get("project_guid"), sequence_id=sequence_id)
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


def _start_execution(revision_id: str, target_sequence_id: str | None = None, force_re_place: bool = False, intro_asset_id: str | None = None, outro_asset_id: str | None = None) -> dict[str, object]:
    revision = database.get_editing_plan_revision(revision_id)
    if not revision: raise HTTPException(404, "Editing plan revision not found.")
    context = database.get_execution_plan_context(revision_id)
    if not context: raise HTTPException(404, "Editing plan request not found.")
    if revision.get("approval_status") != "approved" or revision.get("status") != "completed" or not (revision.get("validation") or {}).get("valid") or not revision.get("plan"):
        raise HTTPException(409, "Only approved, validated plan revisions can be submitted.")
    if revision["plan"].get("project_id") != context["project_id"]:
        raise HTTPException(409, "The editing plan project ID does not match its saved project request.")
    engine_status = premiere_uxp_engine.status()
    if not engine_status["connected"]: raise HTTPException(503, "Premiere panel is disconnected.")
    linked_project = database.get_premiere_project_link(context["project_id"])
    if not linked_project or linked_project["premiere_project_guid"] != engine_status.get("project_guid"):
        raise HTTPException(409, "Link this app project to the currently active Premiere project before execution.")
    source_ids = set(revision["plan"].get("source_asset_ids", []))
    source_ids.update(segment.get("source_asset_id") for segment in revision["plan"].get("segments", []) if segment.get("source_asset_id"))
    optional_clips: dict[str, dict[str, Any]] = {}
    for label, asset_id in (("intro", intro_asset_id), ("outro", outro_asset_id)):
        if not asset_id:
            continue
        asset = database.get_asset(asset_id)
        if not asset or not database.project_has_asset(context["project_id"], asset_id):
            raise HTTPException(409, f"The selected {label} clip is not imported into this project.")
        if asset["media_kind"] != "video":
            raise HTTPException(422, f"Choose a video file for the {label} clip.")
        duration = float((asset.get("metadata") or {}).get("duration") or 0)
        if duration <= 0:
            raise HTTPException(422, f"The selected {label} clip has no readable duration.")
        source_ids.add(asset_id)
        optional_clips[label] = {"asset_id": asset_id, "duration_seconds": duration}
    sync_result = media_service.get_sync(context["project_id"])
    synced_audio = None
    synced_cameras = []
    if sync_result:
        master_id = sync_result.get("master_asset_id")
        master_asset = database.get_asset(master_id) if master_id else None
        master_sync = next((item for item in sync_result.get("clips", []) if item.get("asset_id") == master_id), None)
        if master_asset and master_asset["media_kind"] == "audio" and master_sync and not master_sync.get("manual_review_required"):
            synced_audio = {"asset_id": master_id, "duration_seconds": float((master_asset.get("metadata") or {}).get("duration") or 0), "offset_seconds": float(master_sync.get("offset_seconds") or 0), "normalized_audio_path": master_sync.get("drift_corrected_audio_path") or master_sync.get("normalized_audio_path")}
            source_ids.add(master_id)
        if revision["plan"].get("plan_title") == "Offline podcast rough cut":
            rows = {item["asset_id"]: item for item in sync_result.get("clips", [])}
            for asset_id in revision["plan"].get("source_asset_ids", []):
                asset = database.get_asset(asset_id)
                if not asset or asset["media_kind"] != "video":
                    continue
                row = rows.get(asset_id, {})
                confidence = float(row.get("confidence") or 0)
                drift = float(row.get("drift_ms_per_hour") or 0)
                warning = ""
                if row.get("manual_review_required") or confidence < 0.55 or row.get("drift_warning"):
                    warning = f"{asset['filename']}: low sync confidence ({confidence:.2f}) or drift ({drift:.1f} ms/hour); verify this source before relying on the conform."
                synced_cameras.append({"asset_id": asset_id, "duration_seconds": float((asset.get("metadata") or {}).get("duration") or 0), "offset_seconds": float(row.get("offset_seconds") or 0), "warning": warning})
    authorized = {str(path).replace("\\", "/").casefold() for path in engine_status.get("authorized_media_paths", [])}
    unauthorized: list[str] = []
    for asset_id in source_ids:
        asset = database.get_asset(asset_id)
        if not asset or not database.project_has_asset(context["project_id"], asset_id) or not Path(asset["original_path"]).is_file():
            raise HTTPException(409, f"Plan source asset is missing or is not linked to this project: {asset_id}")
        if str(asset["original_path"]).replace("\\", "/").casefold() not in authorized:
            unauthorized.append(asset["filename"])
    if unauthorized:
        files = ", ".join(sorted(set(unauthorized), key=str.casefold))
        raise HTTPException(409, f"These source files are not authorized in Premiere: {files}. Next: click ‘Select and import media into active project’ in the CEP panel, then return here and execute again.")
    capabilities = set(engine_status.get("capabilities", []))
    sequences = {str(item.get("id") or item.get("sequenceID")): item for item in engine_status.get("sequences", []) if item.get("id") or item.get("sequenceID")}
    if target_sequence_id and target_sequence_id not in sequences:
        raise HTTPException(409, "The selected Premiere sequence is no longer available. Next: click Refresh Premiere status in the CEP panel and select a sequence again.")
    active_sequence_id = engine_status.get("active_sequence_id")
    create_sequence = "sequence_create" in capabilities and not target_sequence_id and not active_sequence_id
    include_export = "export" in capabilities
    selected_sequence_id = target_sequence_id or active_sequence_id or (None if create_sequence else (next(iter(sequences), None) if sequences else None))
    if not create_sequence and not selected_sequence_id:
        raise HTTPException(409, "Premiere has no usable target sequence. The CEP heartbeat returned no active sequence and no available sequences. Open a sequence in Premiere or select one in the target-sequence list, then click Refresh Premiere status in the CEP panel.")
    selected_sequence = sequences.get(str(selected_sequence_id), {})
    if not create_sequence and synced_audio and int(selected_sequence.get("audioTracks") or 0) < 2:
        raise HTTPException(409, "The selected Premiere sequence needs at least two audio tracks. Camera audio is routed through A2 and removed after placement; A1 is reserved for the standalone master recording. Choose a sequence with two or more audio tracks.")
    if "media_import" not in capabilities:
        raise HTTPException(409, "The connected Premiere panel does not support media_import, which this plan needs before placing clips.")
    if "clip_place" not in capabilities:
        raise HTTPException(409, "The connected Premiere panel does not support clip_place, so this plan cannot conform clips.")
    include_vertical_reframe = "vertical_reframe" in capabilities
    supported = {kind for kind in ("media_import", "sequence_create", "clip_place", "export", "vertical_reframe") if kind in capabilities}
    primary_camera_asset_id = next((asset_id for asset_id in revision["plan"].get("source_asset_ids", []) if (database.get_asset(asset_id) or {}).get("media_kind") == "video"), None)
    if primary_camera_asset_id is None:
        primary_camera_asset_id = next((segment.get("source_asset_id") for segment in revision["plan"].get("segments", []) if (database.get_asset(segment.get("source_asset_id")) or {}).get("media_kind") == "video"), None)
    operations = compile_plan(revision["plan"], synced_audio, synced_cameras, create_sequence=create_sequence, include_export=include_export, include_vertical_reframe=include_vertical_reframe, force_re_place=force_re_place, target_sequence_id=selected_sequence_id, primary_camera_asset_id=primary_camera_asset_id, intro_clip=optional_clips.get("intro"), outro_clip=optional_clips.get("outro"))
    # Optional operations must never reach execution preflight without explicit panel support.
    # Keep this guard here as well as in compile_plan so force re-place follows the same rule.
    if "vertical_reframe" not in capabilities:
        operations = [operation for operation in operations if operation.get("kind") != "vertical_reframe"]
    job = database.create_execution_job(revision_id, revision["revision"], operations, supported)
    skipped = "Export skipped because the connected Premiere panel does not advertise export." if not include_export else ""
    if revision["plan"].get("interpretation", {}).get("aspect_ratio") == "9:16" and not include_vertical_reframe:
        skipped = " ".join(part for part in (skipped, "Vertical reframe skipped because this CEP panel does not advertise that optional operation.") if part)
    target = f"Using Premiere sequence {selected_sequence.get('name') or engine_status.get('active_sequence_name') or selected_sequence_id}." if not create_sequence else "A new Premiere sequence will be created."
    job["readiness"] = {"ready": job["status"] == "queued", "reason": job.get("error") or " ".join(item for item in (target, skipped, "Supported operations will run in dependency order.") if item), "supported_operations": sorted(supported)}
    if job["status"] == "queued":
        try: _dispatch_next_operation(job["id"])
        except (ValueError, EngineUnavailable) as error:
            _fail_execution(job["id"], str(error))
        job = database.get_execution_job(job["id"]) or job
        job["readiness"] = {"ready": job["status"] == "executing", "reason": job.get("error") or "Execution dispatched to Premiere panel.", "supported_operations": sorted(supported)}
    return job


class PodcastRoughCutRequest(BaseModel):
    master_audio_asset_id: str
    camera_roles: dict[str, str]
    minimum_shot_seconds: float = Field(default=2.5, ge=0.5, le=10)
    hold_seconds: float = Field(default=0.8, ge=0, le=5)
    pause_wide_seconds: float = Field(default=2.0, ge=0.5, le=30)
    tighten_pauses: bool = False
    pause_padding_seconds: float = Field(default=0.2, ge=0, le=1.0)


@router.post("/projects/{project_id}/podcast-rough-cut")
def create_podcast_rough_cut(project_id: str, body: PodcastRoughCutRequest) -> dict[str, object]:
    if not database.get_project(project_id) or not database.project_has_asset(project_id, body.master_audio_asset_id):
        raise HTTPException(404, "Project or selected master audio asset was not found.")
    assets = {asset["id"]: asset for asset in database.list_media(project_id)}
    if assets[body.master_audio_asset_id]["media_kind"] != "audio":
        raise HTTPException(422, "Choose the external audio-only master recording so its sound can be placed on Premiere A1.")
    sync = media_service.get_sync(project_id) or {}
    if sync.get("master_asset_id") != body.master_audio_asset_id:
        raise HTTPException(409, "Run local sync with the selected external master audio before building the rough cut.")
    videos = {asset_id: asset for asset_id, asset in assets.items() if asset["media_kind"] == "video"}
    roles = {asset_id: role for asset_id, role in body.camera_roles.items() if asset_id in videos}
    roles.update({asset_id: "UNASSIGNED" for asset_id in videos if asset_id not in roles})
    cameras = [asset_id for asset_id, role in roles.items() if role != "UNASSIGNED"]
    if not cameras:
        raise HTTPException(409, "Assign a camera to a speaker or WIDE first.")
    transcript = database.get_transcript(project_id, body.master_audio_asset_id)
    labeled_segments = [row for row in (transcript or {}).get("segments", []) if row.get("speaker_id") and float(row.get("end_seconds") or 0) > float(row.get("start_seconds") or 0)] if transcript and transcript.get("status") == "completed" else []
    if not labeled_segments and transcript and transcript.get("status") == "completed":
        labeled_segments = [row for row in transcript.get("words", []) if row.get("speaker_id") and float(row.get("end_seconds") or 0) > float(row.get("start_seconds") or 0)]
    speaker_segments = labeled_segments
    silence = (transcript or {}).get("audio_analysis", {}).get("silence_intervals", []) if transcript else []
    end = max((float(row.get("end_seconds") or 0) for row in labeled_segments), default=0.0) if labeled_segments else 0.0
    speaker_roles = list(dict.fromkeys(role for role in roles.values() if role.startswith("SPEAKER_")))
    warnings: list[str] = []
    if not labeled_segments:
        master_metadata = assets[body.master_audio_asset_id].get("metadata") or {}
        end = float(master_metadata.get("duration") or 0.0)
        sync_rows_for_audio = {item["asset_id"]: item for item in sync.get("clips", [])}
        microphone_assets = [asset for asset in assets.values() if asset["media_kind"] == "audio" and asset["id"] != body.master_audio_asset_id]
        track_candidates: list[dict[str, Any]] = []
        single_master_without_labels = not labeled_segments and len(microphone_assets) < 2
        if single_master_without_labels:
            wide_camera_id = next((asset_id for asset_id, role in roles.items() if role == "WIDE"), None)
            if wide_camera_id is None:
                wide_camera_id = next(iter(videos), None)
            if wide_camera_id:
                roles[wide_camera_id] = "WIDE"
                cameras = [asset_id for asset_id, role in roles.items() if role != "UNASSIGNED"]
            speaker_segments = [{"speaker_id": "WIDE", "start_seconds": 0.0, "end_seconds": end}]
            warnings.append("Single-file speaker labels are unavailable; using the wide camera for the full cut.")
        elif len(microphone_assets) >= 2:
            for index, asset in enumerate(microphone_assets):
                offset = float(sync_rows_for_audio.get(asset["id"], {}).get("offset_seconds") or 0.0)
                speaker_id = speaker_roles[index % len(speaker_roles)] if speaker_roles else f"SPEAKER_{index:02d}"
                track_candidates.append({"path": asset["original_path"], "offset_seconds": offset, "speaker_id": speaker_id})
        else:
            for asset_id in cameras:
                asset = assets[asset_id]
                if not (asset.get("metadata") or {}).get("has_audio") or roles[asset_id] not in {"SPEAKER_00", "SPEAKER_01"}:
                    continue
                offset = float(sync_rows_for_audio.get(asset_id, {}).get("offset_seconds") or 0.0)
                track_candidates.append({"path": asset["original_path"], "offset_seconds": offset, "speaker_id": roles[asset_id]})
        try:
            speaker_segments = detect_speaker_windows(track_candidates, duration_seconds=end)
        except (RuntimeError, OSError, ValueError) as error:
            warnings.append(f"RMS speaker analysis was unavailable ({error}); using deterministic alternating speakers.")
            speaker_segments = []
        detected_ids = {row["speaker_id"] for row in speaker_segments}
        if len(detected_ids) < 2 and len(speaker_roles) >= 2:
            speaker_segments = alternating_speaker_windows(end, speaker_roles)
            warnings.append("No distinct synced mic activity was measurable; using deterministic 8-second alternating speaker shots. Identical tracks may be treated as crosstalk/WIDE when RMS windows tie.")
        elif speaker_segments:
            warnings.append("No labeled transcript was available; camera switches use offline RMS energy windows from synced camera/mic audio.")
        else:
            speaker_segments = alternating_speaker_windows(end, speaker_roles)
            if speaker_segments:
                warnings.append("No usable isolated audio tracks were available; using deterministic 8-second alternating speaker shots.")
    if end <= 0:
        raise HTTPException(409, "Could not determine the synced master audio duration.")
    if body.tighten_pauses and not silence:
        master_duration = float((assets[body.master_audio_asset_id].get("metadata") or {}).get("duration") or end)
        try:
            silence = detect_silence(Path(assets[body.master_audio_asset_id]["original_path"]), master_duration)["silence_intervals"]
        except (RuntimeError, OSError, ValueError) as error:
            warnings.append(f"Local FFmpeg pause detection could not run ({error}); the rough cut was built without removing detected pauses.")
    shots = switch_shots(speaker_segments, roles, silence_intervals=silence, minimum_shot_seconds=body.minimum_shot_seconds, hold_seconds=body.hold_seconds, pause_wide_seconds=body.pause_wide_seconds, target_end_seconds=end, tighten_silences=body.tighten_pauses, pause_padding_seconds=body.pause_padding_seconds)
    output_end = max((float(shot["end_seconds"]) for shot in shots), default=end)
    sync_rows = {item["asset_id"]: item for item in sync.get("clips", [])}
    camera_track_index = {asset_id: index for index, asset_id in enumerate(cameras)}
    program_track_index = len(cameras)
    segments = []
    for camera_id in cameras:
        row = sync_rows.get(camera_id)
        if row is None:
            warnings.append(f"{videos[camera_id]['filename']}: no sync offset exists; the camera layer will use zero offset.")
        elif row.get("manual_review_required") or float(row.get("confidence") or 0) < 0.55 or row.get("drift_warning"):
            warnings.append(f"{videos[camera_id]['filename']}: low sync confidence or high clock drift; review the offset before relying on this camera.")
    for index, shot in enumerate(shots):
        asset_id = shot["source_asset_id"]
        row = sync_rows.get(asset_id)
        offset = float(row.get("offset_seconds") or 0) if row else 0.0
        warning = ""
        if row is None:
            warning = "sync_warning=No sync result; assumed zero offset"
            warnings.append(f"{videos[asset_id]['filename']}: sync not analyzed; assumed zero offset.")
        elif row.get("manual_review_required") or float(row.get("confidence") or 0) < 0.55 or row.get("drift_warning"):
            warning = f"sync_warning=confidence {float(row.get('confidence') or 0):.2f}; drift {float(row.get('drift_ms_per_hour') or 0):.1f} ms/hour"
            warnings.append(f"{videos[asset_id]['filename']}: low sync confidence or clock drift; review before conform.")
        start, finish = float(shot["start_seconds"]), float(shot["end_seconds"])
        master_start, master_end = float(shot["source_start_seconds"]), float(shot["source_end_seconds"])
        source_in, source_out = max(0.0, master_start - offset), master_end - offset
        duration = float((videos[asset_id].get("metadata") or {}).get("duration") or source_out)
        source_out = min(duration, source_out)
        finish = start + source_out - source_in
        if finish <= start:
            continue
        segments.append({"segment_id": f"podcast-shot-{index + 1:04d}", "source_asset_id": asset_id, "source_in_seconds": source_in, "source_out_seconds": source_out, "timeline_start_seconds": start, "timeline_end_seconds": finish, "purpose": f"Speaker camera {shot['speaker_id']}", "operation_class": "required", "transcript_refs": [], "visual_scene_refs": [], "b_roll_placements": [], "audio_instructions": f"video_track_index={program_track_index}; camera_track_index={camera_track_index[asset_id]}; sync_offset_seconds={offset:.6f}; master_in_seconds={master_start:.6f}; master_out_seconds={master_end:.6f}; {warning}", "captions_enabled": False, "titles_overlays": [], "transition_from_previous": "cut"})
    if not segments:
        raise HTTPException(409, "No valid camera footage overlaps the speaker timeline.")
    warnings = list(dict.fromkeys(warnings))
    audio_instruction = f"Keep synced master audio continuous on A1; tighten_pauses={str(body.tighten_pauses).lower()}; pause_padding_seconds={body.pause_padding_seconds:.3f}."
    master_camera = videos[cameras[0]]
    master_metadata = master_camera.get("metadata") or {}
    width = int(master_metadata.get("width") or 1920)
    height = int(master_metadata.get("height") or 1080)
    aspect_ratio = "9:16" if height > width else "16:9"
    mismatched = [videos[item]["filename"] for item in cameras if (videos[item].get("metadata") or {}).get("width") and (videos[item].get("metadata") or {}).get("height") and (int(videos[item]["metadata"]["width"]) != width or int(videos[item]["metadata"]["height"]) != height)]
    if mismatched:
        warnings.append(f"Camera resolutions differ from {master_camera['filename']} ({width}×{height}); review framing before export: {', '.join(mismatched)}.")
    plan = {"schema_version": "1.0", "project_id": project_id, "plan_title": "Offline podcast rough cut", "interpretation": {"target_duration_seconds": output_end, "aspect_ratio": aspect_ratio, "style": "Podcast multicamera", "pacing": "Speaker-led, wide for crosstalk and pauses", "audience": "Podcast audience", "purpose": "Local rough cut", "required_topics": [], "exclusions": [], "caption_requirements": "None", "branding_requirements": "None", "music_preference": "None", "intro_requirements": "None", "outro_requirements": "None"}, "source_asset_ids": list(dict.fromkeys([*cameras, body.master_audio_asset_id])), "segments": segments, "decisions": [], "global_audio_instructions": audio_instruction, "caption_instructions": "", "intro_instructions": "", "outro_instructions": "", "export_settings": {"container": "mp4", "video_codec": "h264", "audio_codec": "aac", "resolution_width": width, "resolution_height": height, "frame_rate": 30.0, "aspect_ratio": aspect_ratio}}
    plan = EditingPlan.model_validate(plan).model_dump()
    request = database.create_editing_request(project_id, "Offline deterministic podcast camera edit", plan["source_asset_ids"])
    revision = database.create_editing_plan_revision(request["id"], "Generated locally from speakers, sync offsets, and camera roles.")
    database.save_editing_plan_revision(revision["id"], status="completed", plan=plan, validation={"valid": True, "errors": [], "warnings": warnings, "source": "offline_camera_switch"})
    database.approve_editing_plan_revision(revision["id"])
    try:
        job = _start_execution(revision["id"])
    except (ValueError, EngineUnavailable) as error:
        raise HTTPException(409, str(error)) from error
    placements = [{"segment_id": item["segment_id"], "asset_id": item["source_asset_id"], "track": f"V{program_track_index + 1}", "camera_sync_track": f"V{camera_track_index[item['source_asset_id']] + 1}", "timeline_start_seconds": item["timeline_start_seconds"], "timeline_end_seconds": item["timeline_end_seconds"], "sync_offset_seconds": float(sync_rows.get(item["source_asset_id"], {}).get("offset_seconds") or 0)} for item in segments]
    requested = {f"V{index + 1}": asset_id for asset_id, index in camera_track_index.items()}
    requested[f"V{program_track_index + 1}"] = "switched program edit"
    return {"plan": plan, "revision_id": revision["id"], "job": job, "warnings": warnings, "execution_report": {"tracks_created": [], "tracks_requested": requested, "audio_track": "A1", "clips_planned": len(segments), "clip_placements": placements, "sync_warnings": warnings}}


class HeartbeatRequest(BaseModel):
    plugin_id: str = Field(default="com.aivideoautomation.premiere", min_length=1, max_length=100)
    instance_id: str = Field(min_length=1, max_length=100)
    project_guid: str | None = Field(default=None, max_length=100)
    project_name: str | None = Field(default=None, max_length=200)
    plugin_version: str = Field(min_length=1, max_length=40)
    host_version: str = Field(min_length=1, max_length=40)
    capabilities: list[str] = Field(default_factory=list, max_length=100)
    authorized_media_paths: list[str] = Field(default_factory=list, max_length=1000)
    bridge_type: str | None = Field(default=None, max_length=40)
    active_sequence_id: str | None = Field(default=None, max_length=100)
    active_sequence_name: str | None = Field(default=None, max_length=200)
    sequences: list[dict[str, Any]] = Field(default_factory=list, max_length=100)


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


class ExecutePlanRequest(BaseModel):
    target_sequence_id: str | None = Field(default=None, max_length=100)
    force_replace: bool = False
    force_re_place: bool = False
    intro_asset_id: str | None = Field(default=None, max_length=100)
    outro_asset_id: str | None = Field(default=None, max_length=100)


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
        raise HTTPException(503, "Connect the Premiere panel with an open project before linking.")
    return database.set_premiere_project_link(project_id, str(engine["project_guid"]), str(engine.get("project_name") or "Untitled Premiere project"))


@router.post("/plugin/heartbeat")
def plugin_heartbeat(body: HeartbeatRequest) -> dict[str, object]:
    return premiere_uxp_engine.heartbeat(body.plugin_version, body.host_version, body.capabilities, body.plugin_id, body.instance_id, body.project_guid, body.project_name, body.authorized_media_paths, body.bridge_type, body.active_sequence_id, body.active_sequence_name, body.sequences)


@router.post("/uxp/heartbeat")
def heartbeat(body: HeartbeatRequest) -> dict[str, object]:
    return premiere_uxp_engine.heartbeat(body.plugin_version, body.host_version, body.capabilities, body.plugin_id, body.instance_id, body.project_guid, body.project_name, body.authorized_media_paths, body.bridge_type or "premiere_uxp", body.active_sequence_id, body.active_sequence_name, body.sequences)


@router.post("/plans/{revision_id}/execute")
def execute_plan(revision_id: str, body: ExecutePlanRequest | None = None) -> dict[str, object]:
    try: return _start_execution(revision_id, body.target_sequence_id if body else None, bool(body and (body.force_replace or body.force_re_place)), body.intro_asset_id if body else None, body.outro_asset_id if body else None)
    except (ValueError, EngineUnavailable) as error: raise HTTPException(409, str(error)) from error


@router.get("/projects/{project_id}/jobs")
def execution_jobs(project_id: str) -> list[dict[str, object]]:
    return [{**job, "readiness": {"ready": job["status"] == "executing", "reason": job.get("error") or "Required media and clip operations run in dependency order. Sequence creation and export are optional when the CEP panel does not support them."}} for job in database.list_execution_jobs(project_id)]


@router.delete("/projects/{project_id}/jobs/history")
def clear_execution_history(project_id: str) -> dict[str, object]:
    if not database.get_project(project_id):
        raise HTTPException(404, "Project not found.")
    return {"cleared_at": database.clear_execution_history(project_id)}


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


@router.get("/plugin/commands/next")
def plugin_next_command() -> dict[str, object] | None:
    return premiere_uxp_engine.claim_next()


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

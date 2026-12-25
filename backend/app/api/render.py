"""Background API for approved-plan local FFmpeg renders."""

from __future__ import annotations

import re
import json
import math
import os
import shutil
import subprocess
import threading
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.media.probe import probe_media
from app.media.reel_renderer import render_approved_plan
from app.media.service import database, media_service

router = APIRouter(prefix="/media", tags=["local rendering"])
_jobs: dict[str, dict[str, Any]] = {}
_jobs_lock = threading.Lock()


class RenderReelRequest(BaseModel):
    revision_id: str
    brand_theme: Literal["the_pod_studio", "the_audio_studio"] = "the_pod_studio"
    caption_preset: Literal["off", "editorial_mixed", "bold_condensed", "clean_minimal", "handwritten_accent", "brand_pill"] = "off"
    hook_text: str = ""
    music_mode: Literal["none", "duck", "overlay"] = "none"
    music_path: str | None = None
    normalize_audio: bool = True
    lut_path: str | None = None
    logo_path: str | None = None
    logo_corner: Literal["top_left", "top_right", "bottom_left", "bottom_right"] = "top_right"
    intro_path: str | None = None
    outro_path: str | None = None
    overlay_source_gain: float = Field(default=0.08, ge=0, le=0.15)
    punch_in_zooms: bool = False
    show_waveform: bool = False
    sfx_path: str | None = None


@router.post("/projects/{project_id}/render-reel")
def start_reel_render(project_id: str, body: RenderReelRequest) -> dict[str, Any]:
    revision = database.get_editing_plan_revision(body.revision_id)
    if not revision or revision.get("status") != "completed" or revision.get("approval_status") != "approved" or not (revision.get("validation") or {}).get("valid") or not revision.get("plan"):
        raise HTTPException(409, "Auto-render needs an approved, validated editing plan.")
    request = database.get_editing_request(revision["request_id"])
    if not request or request["project_id"] != project_id or revision["plan"].get("project_id") != project_id:
        raise HTTPException(404, "The approved plan was not found in this project.")
    job_id = str(uuid4())
    with _jobs_lock:
        if len(_jobs) > 100:
            for old_id, old_job in list(_jobs.items()):
                if old_job.get("status") in {"completed", "failed"}:
                    _jobs.pop(old_id, None)
                if len(_jobs) <= 80:
                    break
        _jobs[job_id] = {"job_id": job_id, "project_id": project_id, "status": "processing", "output_path": None, "duration_s": None, "warnings": [], "error": None}
    threading.Thread(target=_run_render, args=(job_id, project_id, revision, request, body.model_dump()), daemon=True).start()
    return {"job_id": job_id, "status": "processing"}


@router.get("/projects/{project_id}/render-reel/{job_id}")
def get_reel_render(project_id: str, job_id: str) -> dict[str, Any]:
    with _jobs_lock:
        job = _jobs.get(job_id)
        if not job or job.get("project_id") != project_id:
            raise HTTPException(404, "Render job was not found.")
        return dict(job)


def _run_render(job_id: str, project_id: str, revision: dict[str, Any], request: dict[str, Any], settings: dict[str, Any]) -> None:
    try:
        plan = revision["plan"]
        source_ids = set(request.get("source_asset_ids", [])) | set(plan.get("source_asset_ids", []))
        source_ids.update(str(segment.get("source_asset_id")) for segment in plan.get("segments", []))
        assets = {asset["id"]: asset for asset in database.list_media(project_id)}
        asset_paths = {asset_id: str(assets[asset_id]["original_path"]) for asset_id in source_ids if asset_id in assets}
        transcripts = {asset_id: transcript for asset_id in source_ids if (transcript := database.get_transcript(project_id, asset_id)) and transcript.get("status") == "completed"}
        _align_master_transcript(project_id, assets, transcripts)
        export_directory = media_service.storage / "projects" / project_id / "exports"
        export_directory.mkdir(parents=True, exist_ok=True)
        title = re.sub(r"[^A-Za-z0-9_-]+", "-", str(plan.get("plan_title") or "reel")).strip("-")[:48] or "reel"
        output_path = export_directory / f"{title}-r{revision['revision']}-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{job_id[:8]}.mp4"
        with tempfile.TemporaryDirectory(prefix="thepod-reel-stages-") as stage_directory:
            base_path = Path(stage_directory) / "assembled-base.mp4"
            base_result = render_approved_plan(plan, asset_paths, transcripts, base_path, settings)
            props, overlay_warnings = _remotion_props(plan, transcripts, base_path, settings)
            base_result["warnings"].extend(overlay_warnings)
            remotion_warning = _render_remotion(base_path, output_path, props, Path(__file__).resolve().parents[3] / "remotion-reels")
            if remotion_warning:
                shutil.copy2(base_path, output_path)
                base_result["warnings"].append(remotion_warning)
            result = {**base_result, "output_path": str(output_path)}
        rendered_metadata = probe_media(output_path)
        result["duration_s"] = float(rendered_metadata.get("duration") or result["duration_s"])
        with _jobs_lock:
            _jobs[job_id].update(result, status="completed", project_id=project_id)
    except Exception as error:
        with _jobs_lock:
            _jobs[job_id].update(status="failed", error=str(error)[:1200], project_id=project_id)


def _align_master_transcript(project_id: str, assets: dict[str, dict[str, Any]], transcripts: dict[str, dict[str, Any]]) -> None:
    sync = media_service.get_sync(project_id) or {}
    master_id = sync.get("master_asset_id")
    master = transcripts.get(master_id)
    if not master:
        return
    sync_rows = {row.get("asset_id"): row for row in sync.get("clips", [])}
    for asset_id, asset in assets.items():
        row = sync_rows.get(asset_id) or {}
        if asset.get("media_kind") != "video" or row.get("offset_seconds") is None or row.get("manual_review_required"):
            continue
        offset = float(row.get("offset_seconds") or 0.0)
        aligned = dict(master)
        aligned["words"] = [{**item, "start_seconds": float(item.get("start_seconds") or 0) - offset, "end_seconds": float(item.get("end_seconds") or 0) - offset} for item in master.get("words", [])]
        aligned["segments"] = [{**item, "start_seconds": float(item.get("start_seconds") or 0) - offset, "end_seconds": float(item.get("end_seconds") or 0) - offset} for item in master.get("segments", [])]
        transcripts.setdefault(asset_id, aligned)


def _remotion_props(plan: dict[str, Any], transcripts: dict[str, dict[str, Any]], base_path: Path, settings: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    metadata = probe_media(base_path)
    fps = float(plan.get("export_settings", {}).get("frame_rate") or 30.0)
    width, height = int(metadata.get("width") or 1080), int(metadata.get("height") or 1920)
    words: list[dict[str, Any]] = []
    if settings.get("caption_preset") != "off":
        intro_duration = _optional_video_duration(settings.get("intro_path"))
        timeline_offset = intro_duration
        for segment in plan.get("segments", []):
            source_id = str(segment.get("source_asset_id") or "")
            transcript = transcripts.get(source_id)
            if transcript:
                analysis = transcript.get("audio_analysis") or {}
                english_output = analysis.get("transcription_task") == "translate" or str(transcript.get("language") or "").lower().startswith("en")
                if english_output:
                    entries = transcript.get("words") or transcript.get("segments") or []
                    source_start, source_end = float(segment["source_in_seconds"]), float(segment["source_out_seconds"])
                    for entry in entries:
                        start = max(source_start, float(entry.get("start_seconds") or 0))
                        end = min(source_end, float(entry.get("end_seconds") or 0))
                        text = str(entry.get("text") or entry.get("word") or "").strip()
                        if text and end > start:
                            words.append({"text": text, "start_s": timeline_offset + start - source_start, "end_s": timeline_offset + end - source_start})
            timeline_offset += float(segment.get("source_out_seconds") or 0) - float(segment.get("source_in_seconds") or 0)
        words.sort(key=lambda item: item["start_s"])
    hook_text = str(settings.get("hook_text") or "")[:180]
    warnings: list[str] = []
    if hook_text and not re.fullmatch(r"[\x20-\x7E]*", hook_text):
        hook_text = ""
        warnings.append("The hook banner was skipped; use English text with standard punctuation.")
    logo_path = str(Path(settings["logo_path"]).resolve()) if settings.get("logo_path") and Path(settings["logo_path"]).is_file() else ""
    if settings.get("logo_path") and not logo_path:
        warnings.append("The logo PNG was not found and was skipped.")
    props = {
        "baseVideoPath": str(base_path.resolve()),
        "words": words,
        "brandTheme": settings.get("brand_theme") or "the_pod_studio",
        "captionPreset": settings.get("caption_preset") or "off",
        "hookText": hook_text,
        "logoPath": logo_path,
        "showWaveform": bool(settings.get("show_waveform")),
        "durationInFrames": max(1, math.ceil(float(metadata.get("duration") or 1) * fps)),
        "fps": fps,
        "width": width,
        "height": height,
    }
    if settings.get("caption_preset") != "off" and not words:
        warnings.append("English captions were selected, but no English transcript timestamps matched the plan; the final render has no captions. Choose Translate to English for Urdu speech.")
    return props, warnings


def _optional_video_duration(value: Any) -> float:
    if not value:
        return 0.0
    path = Path(str(value))
    if not path.is_file():
        return 0.0
    try:
        metadata = probe_media(path)
        return float(metadata.get("duration") or 0.0) if metadata.get("has_video") else 0.0
    except (OSError, RuntimeError, ValueError):
        return 0.0


def _render_remotion(base_path: Path, output_path: Path, props: dict[str, Any], remotion_directory: Path) -> str | None:
    bin_directory = remotion_directory / "node_modules" / ".bin"
    remotion_binary = bin_directory / ("remotion.cmd" if os.name == "nt" else "remotion")
    npm = shutil.which("npm.cmd") or shutil.which("npm")
    if not remotion_binary.is_file() or not npm:
        return "FFmpeg assembled the MP4. Remotion overlays are not installed; run `npm install` inside remotion-reels to enable animated branding and captions."
    props_path = base_path.parent / "remotion-props.json"
    props_path.write_text(json.dumps(props, ensure_ascii=False), encoding="utf-8")
    args = [npm, "run", "render", "--", str(output_path), f"--props={props_path}"]
    try:
        if os.name == "nt":
            command = subprocess.list2cmdline(args)
            completed = subprocess.run(command, cwd=remotion_directory, shell=True, capture_output=True, text=True, errors="replace", timeout=3600)
        else:
            completed = subprocess.run(args, cwd=remotion_directory, capture_output=True, text=True, errors="replace", timeout=3600)
    except (OSError, subprocess.TimeoutExpired) as error:
        output_path.unlink(missing_ok=True)
        return f"Remotion overlays did not finish ({error}); the FFmpeg MP4 was kept instead."
    if completed.returncode or not output_path.is_file() or output_path.stat().st_size == 0:
        output_path.unlink(missing_ok=True)
        detail = (completed.stderr or completed.stdout or "No Remotion error details were returned.").strip()[-600:]
        return f"Remotion overlays could not render; the FFmpeg MP4 was kept instead. {detail}"
    return None

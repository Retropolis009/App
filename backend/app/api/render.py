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
from pydantic import BaseModel, ConfigDict, Field

from app.config import REEL_OUTPUT_DIR
from app.media.probe import probe_media, tool_path
from app.media.reel_renderer import render_approved_plan
from app.media.service import database, media_service

router = APIRouter(prefix="/media", tags=["local rendering"])


class ManualReelClip(BaseModel):
    source_media_id: str
    start_s: float = Field(ge=0)
    end_s: float = Field(gt=0)


class RenderReelRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True, alias_generator=lambda value: re.sub(r"_([a-z])", lambda match: match.group(1).upper(), value))

    revision_id: str | None = None
    clips: list[ManualReelClip] | None = None
    brand_theme: Literal["the_pod_studio", "the_audio_studio"] = "the_pod_studio"
    caption_preset: Literal["off", "editorial_mixed", "bold_condensed", "clean_minimal", "handwritten_accent", "brand_pill"] = "off"
    hook_text: str = ""
    music_mode: Literal["none", "duck", "overlay"] = "none"
    music_path: str | None = None
    normalize_audio: bool = True
    reduce_background_noise: bool = True
    noise_reduction_strength: Literal["light", "medium", "strong"] = "medium"
    audio_source: Literal["embedded", "synced_master"] = "embedded"
    override_low_sync_confidence: bool = False
    excluded_ranges: list[ManualReelClip] | None = None
    muted_ranges: list[ManualReelClip] | None = None
    remove_long_pauses: bool = True
    pause_threshold_s: float = Field(default=0.6, ge=0.2, le=5.0)
    pause_padding_s: float = Field(default=0.12, ge=0.0, le=0.5)
    crop_x_percent: float = Field(default=50, ge=0, le=100)
    auto_center_face: bool = True
    lut_path: str | None = None
    logo_path: str | None = None
    logo_corner: Literal["top_left", "top_right", "bottom_left", "bottom_right"] = "top_right"
    intro_path: str | None = None
    outro_path: str | None = None
    overlay_source_gain: float = Field(default=0.08, ge=0, le=0.15)
    punch_in_zooms: bool = False
    show_waveform: bool = False
    sfx_path: str | None = None
    aspect_ratio: Literal["9:16", "1:1", "16:9"] = "9:16"
    punch_in_zoom: bool | None = Field(default=None, alias="punchInZoom")


@router.post("/projects/{project_id}/render-reel")
def start_reel_render(project_id: str, body: RenderReelRequest) -> dict[str, Any]:
    if bool(body.revision_id) == bool(body.clips):
        raise HTTPException(400, "Choose either an approved plan revision or one or more manual clips.")
    revision: dict[str, Any] | None = None
    request: dict[str, Any] = {}
    if body.revision_id:
        revision = database.get_editing_plan_revision(body.revision_id)
        if not revision or revision.get("status") != "completed" or revision.get("approval_status") != "approved" or not (revision.get("validation") or {}).get("valid") or not revision.get("plan"):
            raise HTTPException(409, "Auto-render needs an approved, validated editing plan.")
        request = database.get_editing_request(revision["request_id"]) or {}
        if not request or request["project_id"] != project_id or revision["plan"].get("project_id") != project_id:
            raise HTTPException(404, "The approved plan was not found in this project.")
        plan = revision["plan"]
    else:
        plan = _manual_plan(project_id, body.clips or [], body.aspect_ratio)
    settings = body.model_dump()
    if body.clips:
        settings["aspect_ratio"] = body.aspect_ratio
    else:
        settings.pop("aspect_ratio", None)
    if body.punch_in_zoom is not None:
        settings["punch_in_zooms"] = body.punch_in_zoom
    job = database.create_reel_render_job(project_id)
    threading.Thread(target=_run_render, args=(job["id"], project_id, plan, request, settings), daemon=True).start()
    return {"job_id": job["id"], "status": "queued"}


@router.get("/projects/{project_id}/render-reel/{job_id}")
def get_reel_render(project_id: str, job_id: str) -> dict[str, Any]:
    job = database.get_project_reel_render_job(project_id, job_id)
    if not job:
        raise HTTPException(404, "Render job was not found.")
    return job


def _manual_plan(project_id: str, clips: list[ManualReelClip], aspect_ratio: str) -> dict[str, Any]:
    if not clips:
        raise HTTPException(400, "Add at least one video clip to the Manual Reel Builder.")
    assets = {asset["id"]: asset for asset in database.list_media(project_id)}
    segments: list[dict[str, Any]] = []
    source_ids: list[str] = []
    elapsed = 0.0
    for index, clip in enumerate(clips, 1):
        asset = assets.get(clip.source_media_id)
        if not asset:
            raise HTTPException(400, f"Manual clip {index}: choose media that belongs to this project.")
        if asset.get("media_kind") != "video":
            raise HTTPException(400, f"Manual clip {index}: {asset['filename']} is not a video file.")
        if clip.start_s < 0 or clip.start_s >= clip.end_s:
            raise HTTPException(400, f"Manual clip {index}: enter a start time of 0 or more and an end time greater than the start.")
        try:
            metadata = json.loads(asset.get("metadata_json") or "{}") if isinstance(asset.get("metadata_json"), str) else (asset.get("metadata") or {})
            duration = float(metadata.get("duration") or 0)
        except (TypeError, ValueError):
            duration = 0.0
        if duration <= 0:
            try:
                duration = float(probe_media(Path(asset["original_path"])).get("duration") or 0)
            except Exception as error:
                raise HTTPException(400, f"Manual clip {index}: could not read the duration of {asset['filename']}.") from error
        if clip.end_s > duration:
            raise HTTPException(400, f"Manual clip {index}: end time must be at or before the clip duration ({duration:.2f} seconds).")
        source_ids.append(clip.source_media_id)
        length = clip.end_s - clip.start_s
        segments.append({"segment_id": f"manual-{index}", "source_asset_id": clip.source_media_id, "source_in_seconds": clip.start_s, "source_out_seconds": clip.end_s, "timeline_start_seconds": elapsed, "timeline_end_seconds": elapsed + length, "purpose": "Manual clip selection", "captions_enabled": False, "titles_overlays": [], "b_roll_placements": []})
        elapsed += length
    return {"project_id": project_id, "plan_title": "Manual Reel", "source_asset_ids": list(dict.fromkeys(source_ids)), "segments": segments, "interpretation": {"aspect_ratio": aspect_ratio, "target_duration_seconds": elapsed}, "export_settings": {"aspect_ratio": aspect_ratio, "frame_rate": 30}}


def _run_render(job_id: str, project_id: str, plan: dict[str, Any], request: dict[str, Any], settings: dict[str, Any]) -> None:
    try:
        database.update_reel_render_job(job_id, status="running", stage_note="Preparing source clips")
        source_ids = set(request.get("source_asset_ids", [])) | set(plan.get("source_asset_ids", []))
        source_ids.update(str(segment.get("source_asset_id")) for segment in plan.get("segments", []))
        assets = {asset["id"]: asset for asset in database.list_media(project_id)}
        asset_paths = {asset_id: str(assets[asset_id]["original_path"]) for asset_id in source_ids if asset_id in assets}
        transcripts = {asset_id: transcript for asset_id in source_ids if (transcript := database.get_transcript(project_id, asset_id)) and transcript.get("status") == "completed"}
        original_duration_s = sum(max(0.0, float(s.get("source_out_seconds") or 0) - float(s.get("source_in_seconds") or 0)) for s in plan.get("segments", []))
        pre_warnings: list[str] = []
        plan = _apply_audio_source(project_id, plan, assets, settings, pre_warnings)
        if settings.get("audio_source") == "synced_master":
            _align_master_transcript(project_id, assets, transcripts)
        plan, cut_stats = _apply_cuts_and_pauses(plan, asset_paths, transcripts, settings, pre_warnings)
        export_directory = Path(REEL_OUTPUT_DIR).expanduser() if REEL_OUTPUT_DIR else media_service.storage / "projects" / project_id / "exports"
        export_directory.mkdir(parents=True, exist_ok=True)
        title = re.sub(r"[^A-Za-z0-9_-]+", "-", str(plan.get("plan_title") or "reel")).strip("-")[:48] or "reel"
        output_path = export_directory / f"{title}-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{job_id[:8]}.mp4"
        with tempfile.TemporaryDirectory(prefix="thepod-reel-stages-") as stage_directory:
            base_path = Path(stage_directory) / "assembled-base.mp4"
            database.update_reel_render_job(job_id, stage_note="Assembling clips with FFmpeg")
            base_result = render_approved_plan(plan, asset_paths, transcripts, base_path, settings)
            base_result["warnings"] = [*pre_warnings, *base_result["warnings"]]
            props, overlay_warnings = _remotion_props(plan, transcripts, base_path, settings)
            base_result["warnings"].extend(overlay_warnings)
            database.update_reel_render_job(job_id, stage_note="Rendering branded overlays with Remotion", warnings=base_result["warnings"])
            remotion_warning = _render_remotion(base_path, output_path, props, Path(__file__).resolve().parents[3] / "remotion-reels")
            if remotion_warning:
                shutil.copy2(base_path, output_path)
                base_result["warnings"].append(remotion_warning)
            result = {**base_result, "output_path": str(output_path)}
        rendered_metadata = probe_media(output_path)
        result["duration_s"] = float(rendered_metadata.get("duration") or result["duration_s"])
        summary = {
            "original_duration_s": round(original_duration_s, 2),
            "final_duration_s": round(result["duration_s"], 2),
            "cut_seconds": round(cut_stats["cut_seconds"], 2),
            "pause_cut_seconds": round(cut_stats["pause_cut_seconds"], 2),
            "muted_segments_count": int(cut_stats["muted_segments_count"]),
        }
        database.update_reel_render_job(job_id, status="completed", stage_note="Finished", output_path=str(output_path), duration_s=result["duration_s"], warnings=result["warnings"], summary=summary, error="")
    except Exception as error:
        database.update_reel_render_job(job_id, status="failed", stage_note="Failed", error=str(error)[:1200])


def _apply_audio_source(
    project_id: str,
    plan: dict[str, Any],
    assets: dict[str, dict[str, Any]],
    settings: dict[str, Any],
    warnings: list[str],
) -> dict[str, Any]:
    if settings.get("audio_source", "embedded") != "synced_master":
        return plan
    sync = media_service.get_sync(project_id) or {}
    master_id = sync.get("master_asset_id")
    master_asset = assets.get(master_id) if master_id else None
    if not master_asset or not Path(str(master_asset.get("original_path") or "")).is_file():
        warnings.append("Synced external master audio was selected, but no master audio is synced yet; using embedded video audio.")
        return plan
    sync_rows = {row.get("asset_id"): row for row in sync.get("clips", [])}
    override_low = bool(settings.get("override_low_sync_confidence"))
    next_segments: list[dict[str, Any]] = []
    for segment in plan.get("segments", []):
        source_id = str(segment.get("source_asset_id") or "")
        row = sync_rows.get(source_id) or {}
        confidence = float(row.get("confidence") or 0.0)
        offset = row.get("offset_seconds")
        if offset is None or (confidence < 0.5 and not override_low):
            warnings.append(
                f"Sync confidence for {assets.get(source_id, {}).get('filename', source_id)} is {confidence * 100:.0f}% (below 50%); "
                "using embedded video audio instead."
            )
            next_segments.append(dict(segment))
            continue
        start = float(segment.get("source_in_seconds") or 0.0)
        end = float(segment.get("source_out_seconds") or 0.0)
        audio_start = max(0.0, start + float(offset))
        audio_end = audio_start + (end - start)
        next_segments.append({
            **segment,
            "audio_override_path": str(master_asset["original_path"]),
            "audio_override_start": audio_start,
            "audio_override_end": audio_end,
        })
    return {**plan, "segments": next_segments}


def _subtract_intervals(base: list[tuple[float, float]], cuts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    kept = list(base)
    for cut_start, cut_end in sorted(cuts):
        if cut_end <= cut_start:
            continue
        updated: list[tuple[float, float]] = []
        for start, end in kept:
            if cut_end <= start or cut_start >= end:
                updated.append((start, end))
            else:
                if cut_start > start:
                    updated.append((start, cut_start))
                if cut_end < end:
                    updated.append((cut_end, end))
        kept = updated
    return [(s, e) for s, e in kept if e - s >= 0.10]


def _detect_silences_ffmpeg(path: Path, start_s: float, end_s: float, threshold_s: float) -> list[tuple[float, float]]:
    command = [
        tool_path("ffmpeg"), "-hide_banner", "-nostats",
        "-ss", f"{max(0.0, start_s):.6f}", "-to", f"{end_s:.6f}",
        "-i", str(path),
        "-af", f"silencedetect=noise=-35dB:d={threshold_s:.3f}",
        "-f", "null", "-",
    ]
    try:
        completed = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=180)
    except (OSError, subprocess.TimeoutExpired):
        return []
    silences: list[tuple[float, float]] = []
    cur_start: float | None = None
    for line in (completed.stderr or "").splitlines():
        if "silence_start:" in line:
            match = re.search(r"silence_start:\s*([0-9.]+)", line)
            if match:
                cur_start = start_s + float(match.group(1))
        elif "silence_end:" in line and cur_start is not None:
            match = re.search(r"silence_end:\s*([0-9.]+)", line)
            if match:
                silences.append((cur_start, start_s + float(match.group(1))))
                cur_start = None
    if cur_start is not None and end_s > cur_start:
        silences.append((cur_start, end_s))
    return silences


def _apply_cuts_and_pauses(
    plan: dict[str, Any],
    asset_paths: dict[str, str],
    transcripts: dict[str, dict[str, Any]],
    settings: dict[str, Any],
    warnings: list[str],
) -> tuple[dict[str, Any], dict[str, float | int]]:
    def _group_ranges(raw_items: list[Any]) -> dict[str, list[tuple[float, float]]]:
        grouped: dict[str, list[tuple[float, float]]] = {}
        for item in raw_items or []:
            if isinstance(item, dict):
                aid = str(item.get("source_media_id") or "")
                s, e = float(item.get("start_s") or 0.0), float(item.get("end_s") or 0.0)
            else:
                aid = str(getattr(item, "source_media_id", ""))
                s, e = float(getattr(item, "start_s", 0.0)), float(getattr(item, "end_s", 0.0))
            if aid and e > s:
                grouped.setdefault(aid, []).append((s, e))
        return grouped

    excluded_by_asset = _group_ranges(settings.get("excluded_ranges") or [])
    muted_by_asset = _group_ranges(settings.get("muted_ranges") or [])
    remove_pauses = bool(settings.get("remove_long_pauses", True))
    threshold_s = max(0.2, float(settings.get("pause_threshold_s", 0.6)))
    lead_pad_s = 0.08
    tail_pad_s = 0.14

    stats: dict[str, float | int] = {"cut_seconds": 0.0, "pause_cut_seconds": 0.0, "muted_segments_count": 0}
    if not excluded_by_asset and not muted_by_asset and not remove_pauses:
        return plan, stats

    new_segments: list[dict[str, Any]] = []
    elapsed = 0.0
    removed_pause_count = 0
    removed_segment_count = 0
    for segment in plan.get("segments", []):
        source_id = str(segment.get("source_asset_id") or "")
        seg_start = float(segment.get("source_in_seconds") or 0.0)
        seg_end = float(segment.get("source_out_seconds") or 0.0)
        user_cuts: list[tuple[float, float]] = [
            (max(seg_start, cs), min(seg_end, ce))
            for cs, ce in excluded_by_asset.get(source_id, [])
            if ce > seg_start and cs < seg_end
        ]
        user_mutes: list[tuple[float, float]] = [
            (max(seg_start, ms), min(seg_end, me))
            for ms, me in muted_by_asset.get(source_id, [])
            if me > seg_start and ms < seg_end
        ]
        removed_segment_count += len(user_cuts)
        stats["muted_segments_count"] = int(stats["muted_segments_count"]) + len(user_mutes)
        stats["cut_seconds"] = float(stats["cut_seconds"]) + sum(max(0.0, ce - cs) for cs, ce in user_cuts)

        after_user_cuts = _subtract_intervals([(seg_start, seg_end)], user_cuts)
        kept_intervals = list(after_user_cuts)
        if remove_pauses and after_user_cuts:
            transcript = transcripts.get(source_id)
            transcript = transcript if isinstance(transcript, dict) else None
            word_entries = (transcript or {}).get("words") or []
            segment_entries = (transcript or {}).get("segments") or []
            speech_entries = word_entries or segment_entries
            # Pad transcript speech first, then subtract Cut ranges so padding can
            # never grow back across a Cut boundary.
            excluded_for_speech = user_mutes
            kept_speech: list[tuple[float, float]] = []
            for entry in speech_entries:
                es = float(entry.get("start_seconds") or 0.0)
                ee = float(entry.get("end_seconds") or 0.0)
                if ee <= seg_start or es >= seg_end or ee <= es:
                    continue
                if any(ee > xs and es < xe for xs, xe in excluded_for_speech):
                    continue
                kept_speech.append((max(seg_start, es), min(seg_end, ee)))
            kept_speech.sort()

            if kept_speech:
                # Build tight speech intervals directly from word/segment timestamps
                # Merge gaps shorter than pause_threshold_s; remove longer gaps with 0.08s pre-pad and 0.14s post-pad
                speech_groups: list[tuple[float, float]] = [kept_speech[0]]
                for ss, se in kept_speech[1:]:
                    prev_s, prev_e = speech_groups[-1]
                    if ss - prev_e > threshold_s:
                        removed_pause_count += 1
                        speech_groups.append((ss, se))
                    else:
                        speech_groups[-1] = (prev_s, max(prev_e, se))
                if speech_groups[0][0] - seg_start > lead_pad_s + 0.05:
                    removed_pause_count += 1
                if seg_end - speech_groups[-1][1] > tail_pad_s + 0.05:
                    removed_pause_count += 1
                padded = [(max(seg_start, gs - lead_pad_s), min(seg_end, ge + tail_pad_s)) for gs, ge in speech_groups]
                # Merge padded overlaps, then subtract cuts to preserve hard edges,
                # including directly touching Keep/Cut boundaries.
                merged_padded: list[tuple[float, float]] = [padded[0]]
                for ps, pe in padded[1:]:
                    prev_s, prev_e = merged_padded[-1]
                    if ps <= prev_e:
                        merged_padded[-1] = (prev_s, max(prev_e, pe))
                    else:
                        merged_padded.append((ps, pe))
                intersected = [
                    (lo, hi)
                    for lo, hi in _subtract_intervals(merged_padded, user_cuts)
                    if hi - lo >= 0.10
                ]
                if intersected:
                    kept_intervals = intersected
            elif transcript is None and source_id in asset_paths and Path(asset_paths[source_id]).is_file():
                # Fallback to FFmpeg silencedetect only when no transcript exists
                silences = _detect_silences_ffmpeg(Path(asset_paths[source_id]), seg_start, seg_end, threshold_s)
                pause_cuts: list[tuple[float, float]] = []
                for sil_start, sil_end in silences:
                    if sil_end - sil_start >= threshold_s:
                        inner_start = sil_start + tail_pad_s
                        inner_end = sil_end - lead_pad_s
                        if inner_end > inner_start and inner_end > seg_start and inner_start < seg_end:
                            pause_cuts.append((max(seg_start, inner_start), min(seg_end, inner_end)))
                            removed_pause_count += 1
                kept_intervals = _subtract_intervals(after_user_cuts, pause_cuts)

        kept_after_user_dur = sum(e - s for s, e in after_user_cuts)
        kept_final_dur = sum(e - s for s, e in kept_intervals)
        stats["pause_cut_seconds"] = float(stats["pause_cut_seconds"]) + max(0.0, kept_after_user_dur - kept_final_dur)

        if not kept_intervals:
            continue
        for sub_index, (ks, ke) in enumerate(kept_intervals):
            length = ke - ks
            audio_start = segment.get("audio_override_start")
            sub = {
                **segment,
                "segment_id": f"{segment.get('segment_id', 'seg')}-{sub_index}",
                "source_in_seconds": ks,
                "source_out_seconds": ke,
                "timeline_start_seconds": elapsed,
                "timeline_end_seconds": elapsed + length,
                "muted_windows": [[ms, me] for ms, me in user_mutes if me > ks and ms < ke],
            }
            if audio_start is not None:
                delta = ks - seg_start
                sub["audio_override_start"] = max(0.0, float(audio_start) + delta)
                sub["audio_override_end"] = sub["audio_override_start"] + length
            new_segments.append(sub)
            elapsed += length

    if not new_segments:
        warnings.append("All segments would be removed by the selected cuts/pause thresholds; kept the original clip timing instead.")
        return plan, stats
    if removed_segment_count:
        warnings.append(f"Excluded {removed_segment_count} cut transcript segment range(s).")
    if removed_pause_count:
        warnings.append(f"Trimmed {removed_pause_count} dead-air / long pause region(s) (≥ {threshold_s:.2f}s, {lead_pad_s:.2f}s/{tail_pad_s:.2f}s pad).")
    if stats["muted_segments_count"]:
        warnings.append(f"Muted {stats['muted_segments_count']} transcript segment(s) in audio & captions.")
    return {**plan, "segments": new_segments}, stats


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
    urdu_transcript = False
    if settings.get("caption_preset") != "off":
        intro_duration = _optional_video_duration(settings.get("intro_path"))
        timeline_offset = intro_duration
        for segment in plan.get("segments", []):
            source_id = str(segment.get("source_asset_id") or "")
            transcript = transcripts.get(source_id)
            if transcript:
                analysis = transcript.get("audio_analysis") or {}
                entries = transcript.get("words") or transcript.get("segments") or []
                transcript_text = " ".join([str(transcript.get("text") or ""), *(str(item.get("text") or item.get("word") or "") for item in entries)])
                urdu_script = re.search(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF]", transcript_text) is not None
                english_output = not urdu_script and (analysis.get("transcription_task") == "translate" or str(transcript.get("language") or "").lower().startswith("en"))
                if urdu_script:
                    urdu_transcript = True
                if english_output:
                    source_start, source_end = float(segment["source_in_seconds"]), float(segment["source_out_seconds"])
                    muted_windows = [(float(ms), float(me)) for ms, me in (segment.get("muted_windows") or [])]
                    for entry in entries:
                        raw_start = float(entry.get("start_seconds") or 0)
                        raw_end = float(entry.get("end_seconds") or 0)
                        if any(raw_end > ms and raw_start < me for ms, me in muted_windows):
                            continue
                        start = max(source_start, raw_start)
                        end = min(source_end, raw_end)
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
        if urdu_transcript:
            warnings.append("Captions skipped: transcript is in Urdu — switch Step 2A to 'Translate speech to English' and click Re-run transcript")
        else:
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
    public_directory = base_path.parent / "remotion-public"
    public_directory.mkdir(parents=True, exist_ok=True)
    video_name = "thepod-base-video.mp4"
    shutil.copy2(base_path, public_directory / video_name)
    render_props = {**props, "baseVideoPath": video_name}
    logo_path = Path(str(props.get("logoPath") or ""))
    if logo_path.is_file():
        logo_name = "thepod-logo.png"
        shutil.copy2(logo_path, public_directory / logo_name)
        render_props["logoPath"] = logo_name
    else:
        render_props["logoPath"] = ""
    props_path.write_text(json.dumps(render_props, ensure_ascii=False), encoding="utf-8")
    args = [npm, "run", "render", "--", str(output_path), f"--props={props_path}", f"--public-dir={public_directory}"]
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
        detail = (completed.stderr or completed.stdout or "No Remotion error details were returned.").strip()
        return f"Remotion overlays could not render; the FFmpeg MP4 was kept instead. {detail}"
    return None

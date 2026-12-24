"""Context retrieval, reference-safe validation, and plan generation orchestration."""

import json
import math
import os
import re
from pathlib import Path
from typing import Any

from app.media.editing_plan_provider import EditingPlanProvider
from app.media.editing_plan_schema import EditingPlan
from app.storage.database import Database

STOP_WORDS = {"this", "that", "with", "from", "have", "will", "your", "about", "want", "need", "make", "video", "please", "into", "when", "where", "what", "which", "would", "could", "should", "and", "the", "for", "are", "was", "were", "but", "not", "all", "any", "our", "their", "them", "they", "then", "than", "its", "use", "using", "include", "show"}


def _terms(text: str) -> set[str]:
    return {word for word in re.findall(r"[\w']+", text.casefold()) if len(word) > 2 and word not in STOP_WORDS}


def _score(text: str, terms: set[str]) -> int:
    words = set(re.findall(r"[\w']+", text.casefold()))
    return sum(1 for term in terms if term in words)


def _time_coverage(entries: list[tuple[int, str, dict[str, Any]]], count: int, time_key: str) -> list[tuple[int, str, dict[str, Any]]]:
    ordered = sorted(entries, key=lambda entry: entry[2].get(time_key, 0))
    if len(ordered) <= count:
        return ordered
    if count <= 1:
        return [ordered[0]]
    return [ordered[round(index * (len(ordered) - 1) / (count - 1))] for index in range(count)]


def build_media_context(db: Database, project_id: str, asset_ids: list[str], request_text: str, revision_instruction: str = "") -> tuple[dict[str, Any], dict[str, Any]]:
    project = db.get_project(project_id)
    if not project:
        raise ValueError("Project not found.")
    linked_assets = db.list_media(project_id)
    linked_by_id = {asset["id"]: asset for asset in linked_assets}
    if not asset_ids:
        asset_ids = [asset["id"] for asset in linked_assets]
    if not asset_ids:
        raise ValueError("Import at least one media file before generating an editing plan.")
    if len(asset_ids) > 200:
        raise ValueError("Select no more than 200 media assets for one editing plan.")
    invalid_ids = [asset_id for asset_id in asset_ids if asset_id not in linked_by_id]
    if invalid_ids:
        raise ValueError("One or more selected media files do not belong to this project.")
    selected_assets = [linked_by_id[asset_id] for asset_id in asset_ids]
    sync_path = db.data_dir / "sync" / f"{project_id}.json"
    sync_result = json.loads(sync_path.read_text(encoding="utf-8")) if sync_path.is_file() else None
    sync_by_id = {item.get("asset_id"): item for item in (sync_result or {}).get("clips", [])}
    video_assets = [asset for asset in selected_assets if asset["media_kind"] == "video"]
    if not video_assets:
        raise ValueError("Editing plans require at least one video source.")

    terms = _terms(f"{request_text} {revision_instruction}")
    provider_assets: list[dict[str, Any]] = []
    transcript_entries: list[tuple[int, str, dict[str, Any]]] = []
    visual_entries: list[tuple[int, str, dict[str, Any]]] = []
    transcript_index: dict[str, dict[str, Any]] = {}
    visual_index: dict[str, dict[str, Any]] = {}
    for asset in selected_assets:
        if asset["media_kind"] == "video" and not Path(asset["original_path"]).is_file():
            raise ValueError(f"Source video is unavailable on disk: {asset['filename']}.")
        metadata = asset.get("metadata") or {}
        provider_assets.append({
            "asset_id": asset["id"], "filename": asset["filename"], "media_kind": asset["media_kind"],
            "duration_seconds": metadata.get("duration"), "width": metadata.get("width"), "height": metadata.get("height"),
            "frame_rate": metadata.get("frame_rate"), "video_codec": metadata.get("video_codec"),
            "audio_codec": metadata.get("audio_codec"), "audio_channels": metadata.get("audio_channels"),
            "master_timeline_offset_seconds": sync_by_id.get(asset["id"], {}).get("offset_seconds"),
            "sync_confidence": sync_by_id.get(asset["id"], {}).get("confidence"),
            "sync_manual_override": sync_by_id.get(asset["id"], {}).get("manual_override", False),
            "sync_manual_review_required": sync_by_id.get(asset["id"], {}).get("manual_review_required", True),
        })
        transcript = db.get_transcript(project_id, asset["id"])
        usable_transcript = transcript if transcript and transcript.get("status") == "completed" else None
        transcript_intervals = (usable_transcript or {}).get("audio_analysis", {}).get("silence_intervals", [])
        records = (usable_transcript or {}).get("segments", [])
        ref_kind = "segment"
        if not records:
            records = (usable_transcript or {}).get("words", [])
            ref_kind = "word"
        for index, segment in enumerate(records):
            ref_id = f"transcript:{asset['id']}:{ref_kind}:{index}"
            offset = sync_by_id.get(asset["id"], {}).get("offset_seconds") or 0.0
            indexed = {"ref_id": ref_id, "asset_id": asset["id"], "index": index, "start_seconds": segment.get("start_seconds", 0), "end_seconds": segment.get("end_seconds", 0), "master_timeline_start_seconds": float(segment.get("start_seconds", 0)) + offset, "master_timeline_end_seconds": float(segment.get("end_seconds", 0)) + offset, "text": str(segment.get("text", segment.get("word", ""))).strip(), "speaker_id": segment.get("speaker_id")}
            transcript_index[ref_id] = indexed
            if indexed["text"]:
                transcript_entries.append((_score(indexed["text"], terms), asset["id"], indexed))
        visual = db.get_visual_analysis(project_id, asset["id"])
        usable_visual = visual if visual and visual.get("status") == "completed" else None
        for scene in (usable_visual or {}).get("scenes", []):
            ref_id = f"visual:{asset['id']}:{scene.get('scene_index')}"
            indexed = {key: value for key, value in scene.items() if key != "frame_path"}
            indexed.update({"ref_id": ref_id, "asset_id": asset["id"]})
            offset = sync_by_id.get(asset["id"], {}).get("offset_seconds") or 0.0
            indexed["master_timeline_start_seconds"] = float(scene.get("start_seconds", 0)) + offset
            indexed["master_timeline_end_seconds"] = float(scene.get("end_seconds", 0)) + offset
            visual_index[ref_id] = indexed
            searchable = " ".join([scene.get("description", ""), scene.get("framing", ""), scene.get("spoken_text", ""), *scene.get("subjects", []), *scene.get("objects", []), *scene.get("actions", []), *scene.get("visual_events", [])])
            visual_entries.append((_score(searchable, terms), asset["id"], indexed))
        provider_assets[-1]["transcript_status"] = transcript.get("status") if transcript else "unavailable"
        provider_assets[-1]["silence_intervals"] = transcript_intervals[:80]
        provider_assets[-1]["visual_status"] = visual.get("status") if visual else "unavailable"

    if not transcript_entries and not visual_entries:
        raise ValueError("No completed transcript or visual analysis is available for the selected footage. In Step 2, click Create transcript or Analyze scenes, wait for it to finish, then retry Generate editing plan.")

    # Keep the highest lexical matches while preserving asset coverage and source-time traceability.
    transcript_by_asset: dict[str, list[tuple[int, str, dict[str, Any]]]] = {}
    for entry in transcript_entries:
        transcript_by_asset.setdefault(entry[1], []).append(entry)
    chosen_transcripts: list[dict[str, Any]] = []
    for asset_id, entries in transcript_by_asset.items():
        ranked = sorted(entries, key=lambda entry: (-entry[0], entry[2]["start_seconds"]))
        relevant = [entry for entry in ranked if entry[0] > 0][:25]
        combined = {entry[2]["ref_id"]: entry for entry in relevant}
        for entry in _time_coverage(entries, 15, "start_seconds"):
            combined.setdefault(entry[2]["ref_id"], entry)
        chosen_transcripts.extend(entry[2] for entry in combined.values())
    chosen_transcripts.sort(key=lambda entry: (entry["asset_id"], entry["start_seconds"]))
    chosen_transcripts = chosen_transcripts[:400]

    visual_by_asset: dict[str, list[tuple[int, str, dict[str, Any]]]] = {}
    for entry in visual_entries:
        visual_by_asset.setdefault(entry[1], []).append(entry)
    chosen_visuals: list[dict[str, Any]] = []
    for asset_id, entries in visual_by_asset.items():
        ranked = sorted(entries, key=lambda entry: (-entry[0], entry[2].get("start_seconds", 0)))
        relevant = [entry for entry in ranked if entry[0] > 0][:12]
        combined = {entry[2]["ref_id"]: entry for entry in relevant}
        for entry in _time_coverage(entries, 8, "start_seconds"):
            combined.setdefault(entry[2]["ref_id"], entry)
        chosen_visuals.extend(entry[2] for entry in combined.values())
    chosen_visuals.sort(key=lambda entry: (entry["asset_id"], entry.get("start_seconds", 0)))
    chosen_visuals = chosen_visuals[:300]

    reference_index = {"transcripts": transcript_index, "visual_scenes": visual_index}
    return {
        "project": {"project_id": project_id, "name": project["name"]},
        "natural_language_request": request_text,
        "revision_instruction": revision_instruction,
        "source_media": provider_assets,
        "retrieved_transcript_segments": chosen_transcripts,
        "retrieved_visual_scenes": chosen_visuals,
        "context_note": "Silence intervals are observational only. Transcript and visual records are source references; do not invent missing content. Frame references are local identifiers and source videos are not transmitted. Per-asset master_timeline_offset_seconds maps source-local time to the saved master clock only when sync_manual_review_required is false (or it was manually overridden); ignore uncertain offsets for alignment. Keep every source in/out timestamp in that asset's local media clock because Premiere trims the original source. Never claim low-confidence clips are synchronized.",
    }, reference_index


def validate_editing_plan(raw: dict[str, Any], *, project_id: str, asset_metadata: dict[str, dict[str, Any]], reference_index: dict[str, dict[str, dict[str, Any]]], requested_duration: float | None = None, tolerance: float = 3.0) -> tuple[dict[str, Any] | None, list[str]]:
    try:
        plan = EditingPlan.model_validate(raw)
    except Exception as error:
        return None, [f"Plan schema validation failed: {error}"]
    errors: list[str] = []
    data = plan.model_dump(mode="json")
    if plan.project_id != project_id:
        errors.append("Plan project_id does not match the active project.")
    if not math.isfinite(plan.interpretation.target_duration_seconds) or plan.interpretation.target_duration_seconds <= 0:
        errors.append("Target duration must be a finite positive number.")
    tolerance = max(0.25, tolerance)
    if requested_duration is not None and abs(plan.interpretation.target_duration_seconds - requested_duration) > tolerance:
        errors.append(f"Target duration must honor the explicit requested duration ({requested_duration:g}s ± {tolerance:g}s).")
    if not plan.source_asset_ids or len(set(plan.source_asset_ids)) != len(plan.source_asset_ids):
        errors.append("source_asset_ids must contain at least one unique source media ID.")
    for asset_id in plan.source_asset_ids:
        if asset_id not in asset_metadata:
            errors.append(f"Unknown source media reference: {asset_id}.")
        elif asset_metadata[asset_id].get("media_kind") != "video":
            errors.append(f"Source media reference {asset_id} is not a video.")
    if not plan.segments:
        errors.append("A valid plan must contain at least one editing segment.")
    if not plan.decisions:
        errors.append("The plan must classify material editing operations as required, recommended, or optional.")
    segment_ids: set[str] = set()
    previous_end = 0.0
    timeline_end = 0.0
    used_asset_ids: set[str] = set()
    for index, segment in enumerate(plan.segments):
        prefix = f"Segment {index + 1}"
        if not segment.segment_id or segment.segment_id in segment_ids:
            errors.append(f"{prefix} has an empty or duplicate segment_id.")
        segment_ids.add(segment.segment_id)
        if segment.source_asset_id not in asset_metadata or segment.source_asset_id not in plan.source_asset_ids:
            errors.append(f"{prefix} references source media that is not selected for this plan.")
            continue
        used_asset_ids.add(segment.source_asset_id)
        metadata = asset_metadata[segment.source_asset_id]
        duration = metadata.get("duration")
        if not isinstance(duration, (int, float)) or not math.isfinite(float(duration)) or duration <= 0:
            errors.append(f"{prefix} source media has no valid duration metadata.")
        values = (segment.source_in_seconds, segment.source_out_seconds, segment.timeline_start_seconds, segment.timeline_end_seconds)
        if not all(math.isfinite(value) for value in values):
            errors.append(f"{prefix} contains a non-finite timestamp.")
            continue
        if segment.source_in_seconds < 0 or segment.source_out_seconds <= segment.source_in_seconds:
            errors.append(f"{prefix} has invalid source in/out timestamps.")
        if isinstance(duration, (int, float)) and segment.source_out_seconds > float(duration) + 0.05:
            errors.append(f"{prefix} source out point exceeds media duration ({duration:g}s).")
        source_length = segment.source_out_seconds - segment.source_in_seconds
        timeline_length = segment.timeline_end_seconds - segment.timeline_start_seconds
        if abs(source_length - timeline_length) > 0.05:
            errors.append(f"{prefix} source and timeline durations differ without a supported speed change.")
        if segment.timeline_start_seconds < 0 or segment.timeline_end_seconds <= segment.timeline_start_seconds:
            errors.append(f"{prefix} has invalid timeline timestamps.")
        if abs(segment.timeline_start_seconds - previous_end) > 0.05:
            errors.append(f"{prefix} must begin at the preceding segment's end; gaps and overlaps are unsupported.")
        previous_end = segment.timeline_end_seconds
        timeline_end = segment.timeline_end_seconds
        for ref_id in segment.transcript_refs:
            ref = reference_index["transcripts"].get(ref_id)
            if not ref:
                errors.append(f"{prefix} references unknown transcript data: {ref_id}.")
            elif ref["asset_id"] != segment.source_asset_id or float(ref["end_seconds"]) <= segment.source_in_seconds or float(ref["start_seconds"]) >= segment.source_out_seconds:
                errors.append(f"{prefix} transcript reference {ref_id} does not overlap its source range.")
        for ref_id in segment.visual_scene_refs:
            ref = reference_index["visual_scenes"].get(ref_id)
            if not ref:
                errors.append(f"{prefix} references unknown visual scene data: {ref_id}.")
            elif ref["asset_id"] != segment.source_asset_id or float(ref.get("end_seconds", 0)) <= segment.source_in_seconds or float(ref.get("start_seconds", 0)) >= segment.source_out_seconds:
                errors.append(f"{prefix} visual reference {ref_id} does not overlap its source range.")
        if not segment.transcript_refs and not segment.visual_scene_refs:
            errors.append(f"{prefix} must cite transcript or visual evidence for the selected footage.")
        for placement in segment.b_roll_placements:
            ref_id = placement.visual_scene_ref
            scene = reference_index["visual_scenes"].get(ref_id)
            if not scene:
                errors.append(f"{prefix} references unknown B-roll scene data: {ref_id}.")
                continue
            if scene["asset_id"] not in plan.source_asset_ids:
                errors.append(f"{prefix} B-roll source must be included in source_asset_ids.")
            values = (placement.source_in_seconds, placement.source_out_seconds, placement.timeline_start_seconds, placement.timeline_end_seconds)
            if not all(math.isfinite(value) for value in values):
                errors.append(f"{prefix} B-roll placement has a non-finite timestamp.")
                continue
            if placement.source_in_seconds < float(scene.get("start_seconds", 0)) or placement.source_out_seconds > float(scene.get("end_seconds", 0)) or placement.source_out_seconds <= placement.source_in_seconds:
                errors.append(f"{prefix} B-roll source points must stay within referenced scene {ref_id}.")
            if placement.timeline_start_seconds < segment.timeline_start_seconds or placement.timeline_end_seconds > segment.timeline_end_seconds or placement.timeline_end_seconds <= placement.timeline_start_seconds:
                errors.append(f"{prefix} B-roll timeline placement must stay within the segment.")
            if abs((placement.source_out_seconds - placement.source_in_seconds) - (placement.timeline_end_seconds - placement.timeline_start_seconds)) > 0.05:
                errors.append(f"{prefix} B-roll source and timeline durations differ without a supported speed change.")
        for overlay in segment.titles_overlays:
            if overlay.timeline_start_seconds < segment.timeline_start_seconds or overlay.timeline_end_seconds > segment.timeline_end_seconds or overlay.timeline_end_seconds <= overlay.timeline_start_seconds:
                errors.append(f"{prefix} contains a title/overlay outside its timeline segment.")
    if set(plan.source_asset_ids) - used_asset_ids:
        # B-roll references may legitimately introduce additional source media.
        b_roll_assets = {reference_index["visual_scenes"][placement.visual_scene_ref]["asset_id"] for segment in plan.segments for placement in segment.b_roll_placements if placement.visual_scene_ref in reference_index["visual_scenes"]}
        if set(plan.source_asset_ids) - used_asset_ids - b_roll_assets:
            errors.append("Every listed source asset must be used by a segment or B-roll reference.")
    if abs(timeline_end - plan.interpretation.target_duration_seconds) > tolerance:
        errors.append(f"Timeline duration ({timeline_end:g}s) does not match plan target ({plan.interpretation.target_duration_seconds:g}s) within ±{tolerance:g}s.")
    export = plan.export_settings
    if export.resolution_width <= 0 or export.resolution_height <= 0 or not math.isfinite(export.frame_rate) or export.frame_rate <= 0:
        errors.append("Export resolution and frame rate must be positive.")
    if not export.container.strip() or not export.video_codec.strip() or not export.audio_codec.strip():
        errors.append("Export container and codec settings must be specified.")
    ratios = {"16:9": 16 / 9, "9:16": 9 / 16, "1:1": 1.0, "4:3": 4 / 3}
    expected = ratios.get(plan.interpretation.aspect_ratio)
    if expected and abs(export.resolution_width / export.resolution_height - expected) > 0.03:
        errors.append("Export resolution does not match the interpreted aspect ratio.")
    if export.aspect_ratio != plan.interpretation.aspect_ratio:
        errors.append("Export aspect ratio does not match the interpreted aspect ratio.")
    return (data, []) if not errors else (data, errors)


def _requested_duration(text: str) -> float | None:
    patterns = [
        (r"\b(?:target(?:ed)?\s+(?:duration|length)|duration|runtime|video\s+(?:of|about|around|approximately)|make\s+(?:a\s+)?(?:video|clip)\s+(?:of|about|around))\D{0,24}(\d+(?:\.\d+)?)\s*(?:seconds?|secs?)\b", 1.0),
        (r"\b(?:target(?:ed)?\s+(?:duration|length)|duration|runtime|video\s+(?:of|about|around|approximately)|make\s+(?:a\s+)?(?:video|clip)\s+(?:of|about|around))\D{0,24}(\d+(?:\.\d+)?)\s*(?:minutes?|mins?)\b", 60.0),
        (r"\b(\d+(?:\.\d+)?)\s*(?:seconds?|secs?)\s+(?:long|video|clip)\b", 1.0),
        (r"\b(\d+(?:\.\d+)?)\s*(?:minutes?|mins?)\s+(?:long|video|clip)\b", 60.0),
    ]
    matches = [(float(match.group(1)) * multiplier, match.start()) for pattern, multiplier in patterns for match in re.finditer(pattern, text, re.I)]
    clock = re.search(r"\b(\d{1,2}):(\d{2})(?::(\d{2}))?\b", text)
    if clock:
        groups = clock.groups()
        seconds = int(groups[0]) * 60 + int(groups[1]) if groups[2] is None else int(groups[0]) * 3600 + int(groups[1]) * 60 + int(groups[2])
        matches.append((float(seconds), clock.start()))
    return min(matches, key=lambda item: item[1])[0] if matches else None


def generate_valid_plan(db: Database, project_id: str, request: dict[str, Any], revision: dict[str, Any], provider: EditingPlanProvider, progress: Any = None) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    context, reference_index = build_media_context(db, project_id, request["source_asset_ids"], request["natural_language"], revision["revision_instruction"])
    if revision["revision"] > 1:
        previous = db.list_editing_plan_revisions(request["id"])
        previous = [item for item in previous if item["revision"] < revision["revision"] and item["status"] == "completed" and item["plan"]]
        if previous:
            context["previous_approved_or_draft_plan"] = previous[-1]["plan"]
            context["revision_instruction"] = revision["revision_instruction"] or "Revise the previous plan according to the new instruction."
    asset_metadata = {asset["asset_id"]: {"duration": asset["duration_seconds"], "media_kind": asset["media_kind"]} for asset in context["source_media"]}
    requested_duration = _requested_duration(f"{request['natural_language']} {revision['revision_instruction']}")
    tolerance = float(os.getenv("EDIT_PLAN_DURATION_TOLERANCE_SECONDS", "3"))
    if progress:
        progress("Retrieving transcript and scene context", 0, False)
    if progress:
        progress("Generating structured plan", 0, False)
    candidate = provider.generate(context)
    valid_plan, errors = validate_editing_plan(candidate, project_id=project_id, asset_metadata=asset_metadata, reference_index=reference_index, requested_duration=requested_duration, tolerance=tolerance)
    if errors:
        if progress:
            progress("Correcting plan references and timing", 0, False)
        repair_context = {**context, "previous_candidate_to_correct": candidate}
        candidate = provider.generate(repair_context, correction_errors=errors)
        valid_plan, errors = validate_editing_plan(candidate, project_id=project_id, asset_metadata=asset_metadata, reference_index=reference_index, requested_duration=requested_duration, tolerance=tolerance)
    validation = {"valid": not errors, "errors": errors, "duration_tolerance_seconds": tolerance, "requested_duration_seconds": requested_duration}
    return valid_plan, validation

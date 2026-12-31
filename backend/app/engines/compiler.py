"""Compile an approved plan into a versioned, dependency-ordered operation graph."""
from typing import Any
from uuid import uuid4


def compile_plan(plan: dict[str, Any], synced_audio: dict[str, Any] | None = None, synced_cameras: list[dict[str, Any]] | None = None, *, create_sequence: bool = True, include_export: bool = True, include_vertical_reframe: bool = True, force_re_place: bool = False, target_sequence_id: str | None = None, primary_camera_asset_id: str | None = None, intro_clip: dict[str, Any] | None = None, outro_clip: dict[str, Any] | None = None, supported_kinds: set[str] | None = None, warnings: list[str] | None = None) -> list[dict[str, Any]]:
    operations: list[dict[str, Any]] = []
    master_audio_operations: list[dict[str, Any]] = []
    skipped_kinds: set[str] = set()

    def add(kind: str, parameters: dict[str, Any], refs: list[str] | None = None) -> str:
        if supported_kinds is not None and kind not in supported_kinds:
            skipped_kinds.add(kind)
            return ""
        op_id = str(uuid4())
        operations.append({"id": op_id, "schema_version": "1.0", "kind": kind,
                           "parameters": parameters, "dependencies": [operations[-1]["id"]] if operations else [],
                           "source_refs": refs or [], "status": "queued"})
        return op_id

    media_ids = sorted(set(plan.get("source_asset_ids", [])))
    media_ids = sorted(set([*media_ids, *([intro_clip["asset_id"]] if intro_clip else []), *([outro_clip["asset_id"]] if outro_clip else [])]))
    route_embedded_audio_to_scratch = bool(synced_audio)
    if synced_audio:
        media_ids = sorted(set([*media_ids, synced_audio["asset_id"]]))
    for asset_id in media_ids:
        import_parameters: dict[str, Any] = {"asset_id": asset_id}
        if synced_audio and asset_id == synced_audio["asset_id"] and synced_audio.get("normalized_audio_path"):
            import_parameters["normalized_audio_path"] = synced_audio["normalized_audio_path"]
        add("media_import", import_parameters, [asset_id])
    if create_sequence:
        primary_camera_id = primary_camera_asset_id or next((camera["asset_id"] for camera in (synced_cameras or []) if camera.get("asset_id")), None)
        if primary_camera_id is None:
            primary_camera_id = next((segment.get("source_asset_id") for segment in plan.get("segments", []) if segment.get("source_asset_id")), None)
        explicit_tracks = []
        for segment in plan.get("segments", []):
            instructions = str(segment.get("audio_instructions", ""))
            marker = "video_track_index="
            if marker in instructions:
                try: explicit_tracks.append(max(0, int(instructions.split(marker, 1)[1].split(";", 1)[0])))
                except ValueError: pass
        required_video_tracks = max(len(synced_cameras or []) + (1 if synced_cameras else 0), max(explicit_tracks, default=0) + 1, 1)
        add("sequence_create", {"title": plan.get("plan_title", "AI edit"), "settings": plan.get("export_settings", {}), "primary_camera_asset_id": primary_camera_id, "required_video_tracks": required_video_tracks, "required_audio_tracks": 2 if synced_audio else 1})
    target_duration = float(plan.get("interpretation", {}).get("target_duration_seconds") or 0)
    core_duration = max(target_duration, max((float(segment.get("timeline_end_seconds") or 0) for segment in plan.get("segments", [])), default=0.0))
    intro_duration = max(0.0, float((intro_clip or {}).get("duration_seconds") or 0))
    outro_duration = max(0.0, float((outro_clip or {}).get("duration_seconds") or 0))
    if intro_clip and intro_duration > 0:
        add("clip_place", {"segment_id": "__optional_intro_clip__", "source_asset_id": intro_clip["asset_id"], "source_in_seconds": 0.0, "source_out_seconds": intro_duration, "timeline_start_seconds": 0.0, "timeline_end_seconds": intro_duration, "video_track_index": 0, "audio_track_index": 1 if synced_audio else 0, "mute_embedded_audio": False, "clear_master_audio_before_video": False, "master_audio_asset_id": None, "force_re_place": force_re_place, "sync_offset_seconds": 0.0, "sequence_id": target_sequence_id}, [intro_clip["asset_id"]])
    for track_index, camera in enumerate(synced_cameras or []):
        offset = float(camera.get("offset_seconds") or 0)
        source_in = max(0.0, -offset)
        core_timeline_start = max(0.0, offset)
        length = min(float(camera.get("duration_seconds") or 0) - source_in, target_duration - core_timeline_start)
        if length > 0:
            timeline_start = core_timeline_start + intro_duration
            warning = str(camera.get("warning") or "")
            add("clip_place", {"segment_id": f"__sync_camera_{camera['asset_id']}__", "source_asset_id": camera["asset_id"], "source_in_seconds": source_in, "source_out_seconds": source_in + length, "timeline_start_seconds": timeline_start, "timeline_end_seconds": timeline_start + length, "video_track_index": track_index, "audio_track_index": 1 if route_embedded_audio_to_scratch else 0, "mute_embedded_audio": route_embedded_audio_to_scratch, "clear_master_audio_before_video": bool(synced_audio), "master_audio_asset_id": synced_audio["asset_id"] if synced_audio else None, "force_re_place": force_re_place, "sync_offset_seconds": offset, "sync_warning": warning, "sync_camera_layer": True, "sequence_id": target_sequence_id}, [camera["asset_id"]])
    if synced_audio:
        # The selected standalone master is the reference clock for the edit.
        offset = 0.0
        ranges = []
        if "tighten_pauses=true" in str(plan.get("global_audio_instructions", "")):
            for segment in plan.get("segments", []):
                instructions = str(segment.get("audio_instructions", ""))
                try:
                    source_start = float(instructions.split("master_in_seconds=", 1)[1].split(";", 1)[0])
                    source_end = float(instructions.split("master_out_seconds=", 1)[1].split(";", 1)[0])
                except (ValueError, IndexError):
                    continue
                timeline_start = float(segment["timeline_start_seconds"])
                timeline_end = float(segment["timeline_end_seconds"])
                if ranges and abs(ranges[-1]["source_end"] - source_start) < 1e-5 and abs(ranges[-1]["timeline_end"] - timeline_start) < 1e-5:
                    ranges[-1]["source_end"] = source_end
                    ranges[-1]["timeline_end"] = timeline_end
                else:
                    ranges.append({"source_start": source_start, "source_end": source_end, "timeline_start": timeline_start, "timeline_end": timeline_end})
        else:
            source_in = max(0.0, -offset)
            timeline_start = max(0.0, offset)
            length = min(float(synced_audio["duration_seconds"]) - source_in, target_duration - timeline_start)
            if length > 0:
                ranges.append({"source_start": source_in, "source_end": source_in + length, "timeline_start": timeline_start, "timeline_end": timeline_start + length})
        for index, item in enumerate(ranges):
            source_in = max(0.0, float(item["source_start"]) - offset)
            source_out = min(float(synced_audio["duration_seconds"]), float(item["source_end"]) - offset)
            timeline_start = float(item["timeline_start"]) + intro_duration
            timeline_end = float(item["timeline_end"]) + intro_duration
            if source_out > source_in and timeline_end > timeline_start:
                master_audio_operations.append({"segment_id": f"__synced_master_audio__{index + 1:04d}", "source_asset_id": synced_audio["asset_id"], "source_in_seconds": source_in, "source_out_seconds": source_out, "timeline_start_seconds": timeline_start, "timeline_end_seconds": timeline_end, "video_track_index": -1, "audio_track_index": 0, "sync_master_audio": True, "normalized_audio_path": synced_audio.get("normalized_audio_path"), "force_re_place": force_re_place, "sequence_id": target_sequence_id})
    for segment in plan.get("segments", []):
        sid = segment["segment_id"]
        track_index = 0
        marker = "video_track_index="
        instructions = str(segment.get("audio_instructions", ""))
        if marker in instructions:
            try: track_index = max(0, int(instructions.split(marker, 1)[1].split(";", 1)[0]))
            except ValueError: track_index = 0
        offset = 0.0
        if "sync_offset_seconds=" in instructions:
            try: offset = float(instructions.split("sync_offset_seconds=", 1)[1].split(";", 1)[0])
            except ValueError: offset = 0.0
        warning = instructions.split("sync_warning=", 1)[1] if "sync_warning=" in instructions else ""
        add("clip_place", {"segment_id": sid, "source_asset_id": segment["source_asset_id"], "source_in_seconds": segment["source_in_seconds"], "source_out_seconds": segment["source_out_seconds"], "timeline_start_seconds": float(segment["timeline_start_seconds"]) + intro_duration, "timeline_end_seconds": float(segment["timeline_end_seconds"]) + intro_duration, "video_track_index": track_index, "audio_track_index": 1 if route_embedded_audio_to_scratch else 0, "mute_embedded_audio": route_embedded_audio_to_scratch, "clear_master_audio_before_video": bool(synced_audio), "master_audio_asset_id": synced_audio["asset_id"] if synced_audio else None, "force_re_place": force_re_place, "sync_offset_seconds": offset, "sync_warning": warning, "sequence_id": target_sequence_id}, [segment["source_asset_id"], sid])
        if segment.get("captions_enabled"): add("captions", {"segment_id": sid, "instructions": plan.get("caption_instructions", "")}, [sid, *segment.get("transcript_refs", [])])
        for overlay in segment.get("titles_overlays", []): add("text_overlay", overlay, [sid])
        for broll in segment.get("b_roll_placements", []): add("b_roll_place", broll, [sid, broll.get("visual_scene_ref", "")])
        transition = segment.get("transition_from_previous")
        if transition and transition != "cut": add("transition", {"segment_id": sid, "transition": transition}, [sid])
        if segment.get("audio_instructions") and "video_track_index=" not in str(segment.get("audio_instructions")): add("audio_adjust", {"segment_id": sid, "instructions": segment["audio_instructions"]}, [sid])
    if outro_clip and outro_duration > 0:
        outro_start = intro_duration + core_duration
        add("clip_place", {"segment_id": "__optional_outro_clip__", "source_asset_id": outro_clip["asset_id"], "source_in_seconds": 0.0, "source_out_seconds": outro_duration, "timeline_start_seconds": outro_start, "timeline_end_seconds": outro_start + outro_duration, "video_track_index": 0, "audio_track_index": 1 if synced_audio else 0, "mute_embedded_audio": False, "clear_master_audio_before_video": False, "master_audio_asset_id": None, "force_re_place": force_re_place, "sync_offset_seconds": 0.0, "sequence_id": target_sequence_id}, [outro_clip["asset_id"]])
    for parameters in master_audio_operations:
        add("clip_place", parameters, [parameters["source_asset_id"]])
    for decision in plan.get("decisions", []):
        decision_kind = decision.get("operation")
        if decision_kind == "remove_silence":
            add("silence_removal", {"instructions": plan.get("global_audio_instructions", "")})
        elif decision_kind == "reorder_segments":
            add("clip_rearrange", {"segment_order": [segment.get("segment_id") for segment in plan.get("segments", [])]})
    if include_vertical_reframe and plan.get("interpretation", {}).get("aspect_ratio") == "9:16": add("vertical_reframe", {"aspect_ratio": "9:16", "optional": True})
    if include_export:
        add("export", {"settings": plan.get("export_settings", {})})
    if warnings is not None:
        labels = {
            "captions": "Premiere captions were skipped because this CEP panel does not support caption operations.",
            "text_overlay": "Text overlays were skipped because this CEP panel does not support text overlay operations.",
            "b_roll_place": "B-roll placement was skipped because this CEP panel does not support B-roll operations.",
            "transition": "Transitions were skipped because this CEP panel does not support transition operations.",
            "audio_adjust": "Per-segment audio adjustments were skipped because this CEP panel does not support audio adjustment operations.",
            "silence_removal": "Silence removal was skipped because this CEP panel does not support silence removal operations.",
            "clip_rearrange": "Clip rearrangement was skipped because this CEP panel does not support rearrangement operations.",
            "vertical_reframe": "Vertical reframing was skipped because this CEP panel does not support vertical reframing operations.",
        }
        warnings.extend(labels.get(kind, f"{kind.replace('_', ' ').capitalize()} was skipped because this CEP panel does not support it.") for kind in sorted(skipped_kinds))
    return operations

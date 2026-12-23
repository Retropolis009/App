"""Compile an approved plan into a versioned, dependency-ordered operation graph."""
from typing import Any
from uuid import uuid4


def compile_plan(plan: dict[str, Any]) -> list[dict[str, Any]]:
    operations: list[dict[str, Any]] = []

    def add(kind: str, parameters: dict[str, Any], refs: list[str] | None = None) -> str:
        op_id = str(uuid4())
        operations.append({"id": op_id, "schema_version": "1.0", "kind": kind,
                           "parameters": parameters, "dependencies": [operations[-1]["id"]] if operations else [],
                           "source_refs": refs or [], "status": "queued"})
        return op_id

    media_ids = sorted(set(plan.get("source_asset_ids", [])))
    for asset_id in media_ids:
        add("media_import", {"asset_id": asset_id}, [asset_id])
    add("sequence_create", {"title": plan.get("plan_title", "AI edit"), "settings": plan.get("export_settings", {})})
    for segment in plan.get("segments", []):
        sid = segment["segment_id"]
        add("clip_place", {"segment_id": sid, "source_asset_id": segment["source_asset_id"], "source_in_seconds": segment["source_in_seconds"], "source_out_seconds": segment["source_out_seconds"], "timeline_start_seconds": segment["timeline_start_seconds"], "timeline_end_seconds": segment["timeline_end_seconds"], "video_track_index": 0, "audio_track_index": 0}, [segment["source_asset_id"], sid])
        if segment.get("captions_enabled"): add("captions", {"segment_id": sid, "instructions": plan.get("caption_instructions", "")}, [sid, *segment.get("transcript_refs", [])])
        for overlay in segment.get("titles_overlays", []): add("text_overlay", overlay, [sid])
        for broll in segment.get("b_roll_placements", []): add("b_roll_place", broll, [sid, broll.get("visual_scene_ref", "")])
        transition = segment.get("transition_from_previous")
        if transition and transition != "cut": add("transition", {"segment_id": sid, "transition": transition}, [sid])
        if segment.get("audio_instructions"): add("audio_adjust", {"segment_id": sid, "instructions": segment["audio_instructions"]}, [sid])
    for decision in plan.get("decisions", []):
        decision_kind = decision.get("operation")
        mapped = {"remove_silence": "silence_removal", "reorder_segments": "clip_rearrange", "trim_segment": "clip_trim",
                  "add_caption": "captions", "add_title_overlay": "text_overlay", "add_transition": "transition",
                  "add_b_roll": "b_roll_place", "adjust_audio": "audio_adjust", "set_export_format": "export_config",
                  "create_intro": "text_overlay", "create_outro": "text_overlay"}.get(decision_kind)
        if mapped == "silence_removal": add(mapped, {"instructions": plan.get("global_audio_instructions", "")})
        elif mapped == "clip_rearrange": add(mapped, {"segment_order": [segment.get("segment_id") for segment in plan.get("segments", [])]})
    if plan.get("interpretation", {}).get("aspect_ratio") == "9:16": add("vertical_reframe", {"aspect_ratio": "9:16"})
    add("export", {"settings": plan.get("export_settings", {})})
    return operations

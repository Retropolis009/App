"""Versioned, Premiere-independent structured editing plan contract."""

from typing import Literal

from pydantic import BaseModel, ConfigDict


class StrictPlanModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PlanInterpretation(StrictPlanModel):
    target_duration_seconds: float
    aspect_ratio: Literal["16:9", "9:16", "1:1", "4:3", "custom"]
    style: str
    pacing: str
    audience: str
    purpose: str
    required_topics: list[str]
    exclusions: list[str]
    caption_requirements: str
    branding_requirements: str
    music_preference: str
    intro_requirements: str
    outro_requirements: str


class PlanOverlay(StrictPlanModel):
    text: str
    purpose: str
    timeline_start_seconds: float
    timeline_end_seconds: float


class PlanBrollPlacement(StrictPlanModel):
    visual_scene_ref: str
    source_in_seconds: float
    source_out_seconds: float
    timeline_start_seconds: float
    timeline_end_seconds: float
    purpose: str


class PlanSegment(StrictPlanModel):
    segment_id: str
    source_asset_id: str
    source_in_seconds: float
    source_out_seconds: float
    timeline_start_seconds: float
    timeline_end_seconds: float
    purpose: str
    operation_class: Literal["required", "recommended", "optional"]
    transcript_refs: list[str]
    visual_scene_refs: list[str]
    b_roll_placements: list[PlanBrollPlacement]
    audio_instructions: str
    captions_enabled: bool
    titles_overlays: list[PlanOverlay]
    transition_from_previous: Literal["cut", "cross_dissolve", "dip_to_black", "wipe"] | None


class PlanExportSettings(StrictPlanModel):
    container: Literal["mp4", "mov"]
    video_codec: Literal["h264", "hevc", "prores_422", "prores_4444"]
    audio_codec: Literal["aac", "pcm_s16le"]
    resolution_width: int
    resolution_height: int
    frame_rate: float
    aspect_ratio: str


class PlanDecision(StrictPlanModel):
    operation: Literal["select_segment", "trim_segment", "reorder_segments", "add_caption", "add_title_overlay", "add_transition", "add_b_roll", "adjust_audio", "add_music", "create_intro", "create_outro", "set_export_format"]
    operation_class: Literal["required", "recommended", "optional"]
    rationale: str


class EditingPlan(StrictPlanModel):
    schema_version: Literal["1.0"]
    project_id: str
    plan_title: str
    interpretation: PlanInterpretation
    source_asset_ids: list[str]
    segments: list[PlanSegment]
    decisions: list[PlanDecision]
    global_audio_instructions: str
    caption_instructions: str
    intro_instructions: str
    outro_instructions: str
    export_settings: PlanExportSettings

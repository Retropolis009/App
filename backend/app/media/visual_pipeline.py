"""Select existing scene keyframes and associate visual results with media time."""

from pathlib import Path
from typing import Any

from app.media.analysis import extract_frame
from app.media.segmentation import segments_from_scenes
from app.media.visual_provider import VisualAnalysisProvider


def analyze_scenes(
    *, asset: dict[str, Any], scene_detection: dict[str, Any], keyframes: list[str],
    provider: VisualAnalysisProvider, sample_every: int = 1, max_frames: int = 80,
    transcript: dict[str, Any] | None = None, progress: Any = None, cached_scenes: list[dict[str, Any]] | None = None,
    on_api_call: Any = None,
) -> list[dict[str, Any]]:
    metadata = asset.get("metadata") or {}
    duration = float(metadata.get("duration") or 0)
    if duration <= 0:
        raise RuntimeError("Video duration is unavailable; cannot associate visual analysis with its timeline.")
    changes = sorted({float(value) for value in scene_detection.get("scene_changes_seconds", []) if 0 < float(value) < duration})
    intervals = segments_from_scenes(duration, {"scene_changes_seconds": changes})
    thumbnail = asset.get("thumbnail_path")
    if not keyframes and not (thumbnail and Path(thumbnail).is_file()):
        raise RuntimeError("No extracted keyframes or thumbnail are available. Wait for local media analysis to finish.")

    candidates_by_scene: dict[int, tuple[int, float, float, float, Path]] = {}
    # A scene-change keyframe represents the scene beginning at that cut.
    if thumbnail and Path(thumbnail).is_file():
        first_timestamp = max(0.1, min(duration * 0.15, 30))
        first_scene = next((i for i, interval in enumerate(intervals) if interval["start_seconds"] <= first_timestamp < (interval["end_seconds"] or duration)), 0)
        if first_scene == 0:
            candidates_by_scene[first_scene] = (first_scene, 0.0, float(intervals[0]["end_seconds"] or duration), first_timestamp, Path(thumbnail))
        else:
            source = Path(asset["original_path"])
            opening_path = Path(keyframes[0]).parent / "visual-opening.jpg" if keyframes else Path(thumbnail).parent / f"{asset['id']}-visual-opening.jpg"
            opening_timestamp = min(0.1, duration / 2)
            if not opening_path.is_file() or opening_path.stat().st_size == 0:
                extract_frame(source, opening_path, opening_timestamp)
            candidates_by_scene[0] = (0, 0.0, float(intervals[0]["end_seconds"] or duration), opening_timestamp, opening_path)
    else:
        source = Path(asset["original_path"])
        opening_path = Path(keyframes[0]).parent / "visual-opening.jpg"
        opening_timestamp = min(0.1, duration / 2)
        if not opening_path.is_file() or opening_path.stat().st_size == 0:
            extract_frame(source, opening_path, opening_timestamp)
        candidates_by_scene[0] = (0, 0.0, float(intervals[0]["end_seconds"] or duration), opening_timestamp, opening_path)
    for index, path in enumerate(keyframes):
        if index >= len(changes):
            break
        if not Path(path).is_file():
            continue
        scene_index = index + 1
        interval = intervals[scene_index]
        candidates_by_scene[scene_index] = (scene_index, float(interval["start_seconds"]), float(interval["end_seconds"] or duration), changes[index], Path(path))

    # One frame per scene by default; optional stride and hard cap bound API cost.
    selected = [item for _, item in sorted(candidates_by_scene.items()) if item[0] % max(1, sample_every) == 0]
    if len(selected) > max_frames:
        selected = [selected[round(i * (len(selected) - 1) / max(1, max_frames - 1))] for i in range(max_frames)]
    if not selected:
        raise RuntimeError("Frame sampling selected no frames.")

    transcript_segments = (transcript or {}).get("segments", [])
    if not transcript_segments:
        transcript_segments = (transcript or {}).get("words", [])
    selected_indexes = {item[0] for item in selected}
    results: dict[int, dict[str, Any]] = {
        int(item["scene_index"]): item for item in (cached_scenes or [])
        if int(item.get("scene_index", -1)) in selected_indexes
    }
    for index, (scene_index, start, end, timestamp, frame_path) in enumerate(selected, start=1):
        cached = results.get(scene_index)
        expected_detail = getattr(provider, "detail", "high")
        if cached and abs(float(cached.get("frame_timestamp_seconds", -1000)) - timestamp) < 0.01 and cached.get("frame_path") == str(frame_path) and cached.get("detail", "high") == expected_detail:
            if progress:
                progress(index, len(selected), [results[key] for key in sorted(results)])
            continue
        visual = provider.analyze_frame(frame_path, timestamp)
        if on_api_call:
            on_api_call()
        spoken_text = " ".join(
            str(item.get("text", "")).strip()
            for item in transcript_segments
            if float(item.get("end_seconds", 0)) > start and float(item.get("start_seconds", 0)) < end
        ).strip()
        results[scene_index] = {
            "scene_index": scene_index,
            "start_seconds": start,
            "end_seconds": end,
            "frame_timestamp_seconds": timestamp,
            "frame_path": str(frame_path),
            "detail": expected_detail,
            **visual,
            "spoken_text": spoken_text,
            "speech_present": bool(spoken_text) if transcript and transcript.get("status") == "completed" else None,
        }
        if progress:
            progress(index, len(selected), [results[key] for key in sorted(results)])

    return [results[index] for index in sorted(results)]

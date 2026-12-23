from typing import Any


def segments_from_scenes(duration: float | None, scene_result: dict[str, Any]) -> list[dict[str, float | None]]:
    """Build time ranges from measured FFmpeg scene boundaries."""
    boundaries = sorted({max(0.0, float(value)) for value in scene_result.get("scene_changes_seconds", []) if duration is None or float(value) < duration})
    points: list[float | None] = [0.0, *boundaries]
    if duration is not None and duration >= 0:
        points.append(float(duration))
    else:
        points.append(None)
    return [{"start_seconds": start, "end_seconds": end} for start, end in zip(points, points[1:]) if end is None or start < end]

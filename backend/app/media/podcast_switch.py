"""Deterministic, offline podcast camera selection and plan construction."""

from __future__ import annotations

from typing import Any


def switch_shots(
    speaker_segments: list[dict[str, Any]],
    camera_roles: dict[str, str],
    *,
    wide_asset_id: str | None = None,
    silence_intervals: list[dict[str, Any]] | None = None,
    minimum_shot_seconds: float = 2.5,
    hold_seconds: float = 0.8,
    pause_wide_seconds: float = 2.0,
    target_end_seconds: float | None = None,
    tighten_silences: bool = False,
    pause_padding_seconds: float = 0.2,
) -> list[dict[str, Any]]:
    """Return a contiguous shot list; timestamps are on the master clock."""
    minimum_shot_seconds = max(0.0, float(minimum_shot_seconds))
    hold_seconds = max(0.0, float(hold_seconds))
    rows = sorted((row for row in speaker_segments if row.get("speaker_id") and row.get("end_seconds", 0) > row.get("start_seconds", 0)), key=lambda x: float(x["start_seconds"]))
    if target_end_seconds is None:
        target_end_seconds = max((float(row["end_seconds"]) for row in rows), default=0.0)
    if target_end_seconds <= 0:
        return []
    available = {speaker: asset for asset, speaker in camera_roles.items() if speaker not in {"UNASSIGNED", "WIDE"}}
    wide = wide_asset_id or next((asset for asset, role in camera_roles.items() if role == "WIDE"), None)
    boundaries = {0.0, float(target_end_seconds)}
    for row in rows:
        boundaries.update((max(0.0, float(row["start_seconds"])), min(target_end_seconds, float(row["end_seconds"]))))
    silences = silence_intervals or []
    removed = []
    for gap in silences:
        boundaries.update((max(0.0, float(gap["start_seconds"])), min(target_end_seconds, float(gap["end_seconds"]))))
        cut_start = float(gap["start_seconds"]) + max(0.0, pause_padding_seconds)
        cut_end = float(gap["end_seconds"]) - max(0.0, pause_padding_seconds)
        if tighten_silences and cut_end > cut_start:
            removed.append((cut_start, cut_end))
            boundaries.update((cut_start, cut_end))
    points = sorted(point for point in boundaries if 0 <= point <= target_end_seconds)
    raw: list[dict[str, Any]] = []
    prior_camera: str | None = None
    for start, end in zip(points, points[1:]):
        if end - start <= 1e-6:
            continue
        if any(cut_start <= start and cut_end >= end for cut_start, cut_end in removed):
            continue
        active = {row.get("speaker_id") for row in rows if float(row["start_seconds"]) < end and float(row["end_seconds"]) > start}
        is_silent = any(float(item["start_seconds"]) <= start and float(item["end_seconds"]) >= end for item in silences)
        if len(active) > 1:
            # Very short acknowledgements are treated as an interruption of
            # the current shot rather than a cut to the wide camera.
            camera, speaker = (prior_camera, "HOLD") if prior_camera and end - start < hold_seconds else (wide, "WIDE")
        elif is_silent and end - start >= pause_wide_seconds:
            camera, speaker = wide, "WIDE"
        elif len(active) == 1:
            speaker = next(iter(active))
            proposed = available.get(str(speaker))
            if proposed and prior_camera and proposed != prior_camera and end - start < hold_seconds:
                camera = prior_camera
            else:
                camera = proposed or wide
        else:
            speaker = "WIDE"
            camera = wide or prior_camera
        camera = camera or next(iter(available.values()), wide)
        if camera is None:
            continue
        if raw and raw[-1]["source_asset_id"] == camera and abs(float(raw[-1]["end_seconds"]) - start) <= 1e-6:
            raw[-1]["end_seconds"] = end
        else:
            raw.append({"start_seconds": start, "end_seconds": end, "source_asset_id": camera, "speaker_id": speaker})
        prior_camera = camera
    # Merge short shots into their longer neighbor, preserving crosstalk wide shots.
    index = 0
    while index < len(raw):
        shot = raw[index]
        if shot["end_seconds"] - shot["start_seconds"] < minimum_shot_seconds and len(raw) > 1:
            neighbor = index - 1 if index else index + 1
            if (neighbor < index and abs(float(raw[neighbor]["end_seconds"]) - float(shot["start_seconds"])) > 1e-6) or (neighbor > index and abs(float(shot["end_seconds"]) - float(raw[neighbor]["start_seconds"])) > 1e-6):
                index += 1
                continue
            shot["source_asset_id"] = raw[neighbor]["source_asset_id"]
            shot["speaker_id"] = raw[neighbor]["speaker_id"]
            if neighbor < index:
                raw[neighbor]["end_seconds"] = shot["end_seconds"]
                raw.pop(index)
                index = max(0, index - 1)
                continue
            else:
                raw[neighbor]["start_seconds"] = shot["start_seconds"]
                raw.pop(index)
                continue
        index += 1
    if removed:
        for shot in raw:
            source_start, source_end = float(shot["start_seconds"]), float(shot["end_seconds"])
            removed_before_start = sum(max(0.0, min(source_start, cut_end) - cut_start) for cut_start, cut_end in removed if cut_start < source_start)
            removed_before_end = sum(max(0.0, min(source_end, cut_end) - cut_start) for cut_start, cut_end in removed if cut_start < source_end)
            shot["source_start_seconds"], shot["source_end_seconds"] = source_start, source_end
            shot["start_seconds"], shot["end_seconds"] = source_start - removed_before_start, source_end - removed_before_end
    else:
        for shot in raw:
            shot["source_start_seconds"], shot["source_end_seconds"] = shot["start_seconds"], shot["end_seconds"]
    return raw

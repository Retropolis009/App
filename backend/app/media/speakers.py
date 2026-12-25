"""Small, dependency-free multitrack speaker attribution helpers."""

from __future__ import annotations

import math
import logging
import os
import tempfile
import wave
from array import array
from pathlib import Path
from typing import Any

from app.media.analysis import run_ffmpeg

logger = logging.getLogger(__name__)


def diarize_multitrack(words: list[dict[str, Any]], tracks: list[dict[str, Any]], *, window_seconds: float = 0.12) -> list[dict[str, Any]]:
    """Assign words from separately recorded mics using local RMS energy.

    Track rows have ``path`` and ``offset_seconds`` (source time to master time).
    Ties/near ties remain unassigned as likely crosstalk.
    """
    if not tracks:
        return words
    window_seconds = max(0.04, min(0.5, window_seconds))
    results: list[tuple[str, float, float, float]] = []
    with tempfile.TemporaryDirectory(prefix="thepod-speakers-") as folder:
        for index, track in enumerate(tracks):
            target = Path(folder) / f"mic-{index}.wav"
            run_ffmpeg(["-v", "error", "-y", "-i", str(track["path"]), "-vn", "-ac", "1", "-ar", "8000", "-c:a", "pcm_s16le", str(target)])
            with wave.open(str(target), "rb") as audio:
                rate = audio.getframerate()
                pcm = array("h")
                pcm.frombytes(audio.readframes(audio.getnframes()))
            width = max(1, round(rate * window_seconds))
            # Ignore very quiet room noise by using a per-file noise floor.
            energies = []
            for start in range(0, len(pcm), width):
                chunk = pcm[start:start + width]
                rms = math.sqrt(sum(sample * sample for sample in chunk) / max(1, len(chunk)))
                energies.append(rms)
            floor = max(80.0, sorted(energies)[max(0, int(len(energies) * 0.2) - 1)] * 1.7) if energies else 80.0
            offset = float(track.get("offset_seconds") or 0.0)
            speaker = str(track.get("speaker_id") or f"SPEAKER_{index:02d}")
            results.append((speaker, offset, rate / width, floor))
            track["_energies"] = energies

        for word in words:
            midpoint = (float(word["start_seconds"]) + float(word["end_seconds"])) / 2
            scores = []
            for track, (speaker, offset, windows_per_second, floor) in zip(tracks, results):
                index = int((midpoint - offset) * windows_per_second)
                energies = track.get("_energies", [])
                energy = energies[index] if 0 <= index < len(energies) else 0.0
                scores.append((energy / max(1.0, floor), speaker, 1.0))
            ranked = sorted(scores, reverse=True)
            if ranked and ranked[0][0] >= ranked[0][2] and (len(ranked) == 1 or ranked[0][0] >= ranked[1][0] * 1.35):
                word["speaker_id"] = ranked[0][1]
            else:
                word["speaker_id"] = None
    for track in tracks:
        track.pop("_energies", None)
    return words


def diarize_pyannote(words: list[dict[str, Any]], audio_path: Path) -> list[dict[str, Any]]:
    """Optional plugin. Imports lazily so pyannote never affects app startup."""
    try:
        from pyannote.audio import Pipeline
    except ImportError as error:
        raise RuntimeError("Single-track diarization needs the optional pyannote.audio package. Install it in a compatible Python environment, or use multi-track mic mode.") from error
    token = os.getenv("HF_TOKEN")
    if not token:
        raise RuntimeError("Single-track pyannote diarization needs HF_TOKEN and an accepted local model license. Multi-track mode works without a token.")
    pipeline = Pipeline.from_pretrained(os.getenv("PYANNOTE_DIARIZATION_MODEL", "pyannote/speaker-diarization-3.1"), token=token)
    device = "cpu"
    try:
        import torch
        if torch.cuda.is_available():
            pipeline.to(torch.device("cuda"))
            device = "cuda"
        else:
            pipeline.to(torch.device("cpu"))
    except Exception as error:
        logger.warning("Speaker-diarization GPU setup failed; continuing on CPU. Details: %s", error)
        try:
            import torch
            pipeline.to(torch.device("cpu"))
        except Exception:
            pass
    try:
        diarization = pipeline(str(audio_path))
    except Exception as error:
        if device != "cuda":
            raise
        logger.warning("Speaker diarization failed on GPU; retrying on CPU. Details: %s", error)
        import torch
        pipeline.to(torch.device("cpu"))
        diarization = pipeline(str(audio_path))
    turns = list(diarization.itertracks(yield_label=True))
    for word in words:
        start, end = float(word["start_seconds"]), float(word["end_seconds"])
        best = (0.0, None)
        for turn, _, label in turns:
            overlap = max(0.0, min(end, turn.end) - max(start, turn.start))
            if overlap > best[0]:
                best = (overlap, str(label))
        word["speaker_id"] = best[1]
    return words


def detect_speaker_windows(tracks: list[dict[str, Any]], *, duration_seconds: float, window_seconds: float = 1.0) -> list[dict[str, Any]]:
    """Estimate speaker activity from synced isolated mic/camera audio tracks."""
    if duration_seconds <= 0 or not tracks:
        return []
    window_seconds = max(0.25, min(2.0, float(window_seconds)))
    track_energies: list[tuple[str, float, float, list[float]]] = []
    with tempfile.TemporaryDirectory(prefix="thepod-speaker-windows-") as folder:
        for index, track in enumerate(tracks):
            target = Path(folder) / f"track-{index}.wav"
            run_ffmpeg(["-v", "error", "-y", "-i", str(track["path"]), "-vn", "-ac", "1", "-ar", "8000", "-c:a", "pcm_s16le", str(target)])
            with wave.open(str(target), "rb") as audio:
                rate = audio.getframerate()
                pcm = array("h")
                pcm.frombytes(audio.readframes(audio.getnframes()))
            width = max(1, round(rate * window_seconds))
            energies = [math.sqrt(sum(sample * sample for sample in pcm[start:start + width]) / max(1, len(pcm[start:start + width]))) for start in range(0, len(pcm), width)]
            floor = max(80.0, sorted(energies)[max(0, int(len(energies) * 0.2) - 1)] * 1.7) if energies else 80.0
            track_energies.append((str(track.get("speaker_id") or f"SPEAKER_{index:02d}"), float(track.get("offset_seconds") or 0), floor, energies))

    per_speaker: dict[str, list[dict[str, Any]]] = {}
    steps = int(math.ceil(duration_seconds / window_seconds))
    for index in range(steps):
        start, end = index * window_seconds, min(duration_seconds, (index + 1) * window_seconds)
        scores = []
        for speaker, offset, floor, energies in track_energies:
            source_midpoint = (start + end) / 2 - offset
            energy_index = int(source_midpoint / window_seconds)
            energy = energies[energy_index] if 0 <= energy_index < len(energies) else 0.0
            scores.append((energy / max(1.0, floor), speaker))
        ranked = sorted(scores, reverse=True)
        if not ranked or ranked[0][0] < 1.0:
            continue
        selected = [ranked[0][1]]
        if len(ranked) > 1 and ranked[1][0] >= ranked[0][0] / 1.35:
            selected = [ranked[0][1], ranked[1][1]]
        for speaker in selected:
            rows = per_speaker.setdefault(speaker, [])
            if rows and abs(float(rows[-1]["end_seconds"]) - start) <= 1e-6:
                rows[-1]["end_seconds"] = end
            else:
                rows.append({"speaker_id": speaker, "start_seconds": start, "end_seconds": end})
    return sorted((row for rows in per_speaker.values() for row in rows), key=lambda row: (row["start_seconds"], row["speaker_id"]))


def alternating_speaker_windows(duration_seconds: float, speaker_ids: list[str], *, window_seconds: float = 8.0) -> list[dict[str, Any]]:
    """Deterministic no-transcript fallback for unisolated or unavailable audio."""
    speakers = list(dict.fromkeys(speaker_ids))
    if duration_seconds <= 0 or not speakers:
        return []
    if len(speakers) == 1:
        return [{"speaker_id": speakers[0], "start_seconds": 0.0, "end_seconds": duration_seconds}]
    rows = []
    start = 0.0
    index = 0
    while start < duration_seconds:
        end = min(duration_seconds, start + window_seconds)
        rows.append({"speaker_id": speakers[index % len(speakers)], "start_seconds": start, "end_seconds": end})
        start, index = end, index + 1
    return rows

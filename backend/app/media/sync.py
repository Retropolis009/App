"""Offline audio sync proposals for camera and recorder assets."""
from __future__ import annotations
import json
import hashlib
import math
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from app.media.probe import probe_media, tool_path

SAMPLE_RATE = 16_000
WINDOW_SECONDS = 12
MAX_SEARCH_SECONDS = 90


def normalize_audio_48k(path: Path, cache_dir: Path | None = None, drift_ppm: float | None = None) -> Path:
    """Create/reuse a non-destructive cached 48 kHz PCM copy for sync or drift correction."""
    cache_dir = cache_dir or Path.home() / ".ai-video-automation" / "sync-cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    stat = path.stat()
    identity = f"{path.resolve()}|{stat.st_size}|{stat.st_mtime_ns}|48000|{drift_ppm or 0:.4f}"
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]
    suffix = "-drift" if drift_ppm is not None else ""
    output = cache_dir / f"{digest}{suffix}-48k.wav"
    if output.is_file() and output.stat().st_size > 44:
        return output
    command = [tool_path("ffmpeg"), "-v", "error", "-i", str(path), "-map", "0:a:0", "-vn", "-ac", "2", "-ar", "48000"]
    if drift_ppm is not None:
        corrected_rate = round(48_000 * (1.0 + float(drift_ppm) / 1_000_000.0))
        command.extend(["-af", f"asetrate={corrected_rate},aresample=48000"])
    command.extend(["-c:a", "pcm_s24le", "-y", str(output)])
    result = subprocess.run(command, capture_output=True, timeout=3600)
    if result.returncode or not output.is_file() or output.stat().st_size <= 44:
        output.unlink(missing_ok=True)
        raise RuntimeError(result.stderr.decode(errors="replace")[-1200:] or f"FFmpeg could not create the 48 kHz cached copy for {path.name}.")
    return output


def _audio(path: Path, start: float, duration: float) -> np.ndarray:
    import numpy as np
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as scratch:
        target = Path(scratch.name)
    try:
        result = subprocess.run([tool_path("ffmpeg"), "-v", "error", "-ss", f"{max(0, start):.6f}", "-i", str(path), "-t", str(duration), "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "s16le", "-y", str(target)], capture_output=True, timeout=180)
        if result.returncode:
            raise RuntimeError(result.stderr.decode(errors="replace")[-800:] or "FFmpeg could not extract a sync sample.")
        return np.fromfile(target, dtype=np.int16).astype(np.float32) / 32768.0
    finally:
        target.unlink(missing_ok=True)


def _match(master: np.ndarray, candidate: np.ndarray) -> tuple[float, float]:
    import numpy as np
    master = master - np.mean(master)
    candidate = candidate - np.mean(candidate)
    if len(master) < SAMPLE_RATE * 5 or len(candidate) < len(master) + 1:
        return 0.0, 0.0
    n = 1 << (len(master) + len(candidate) - 2).bit_length()
    cross_spectrum = np.fft.rfft(candidate, n) * np.conj(np.fft.rfft(master, n))
    corr = np.fft.irfft(cross_spectrum, n)
    valid = corr[: len(candidate) - len(master) + 1]
    energy = np.fft.irfft(np.fft.rfft(candidate * candidate, n) * np.conj(np.fft.rfft(np.ones(len(master)), n)), n)[:len(valid)]
    norm = np.sqrt(np.maximum(energy, 1e-12) * float(np.dot(master, master)))
    scores = valid / norm
    gcc_phat = np.fft.irfft(cross_spectrum / np.maximum(np.abs(cross_spectrum), 1e-12), n)[:len(valid)]
    peak = int(np.argmax(np.abs(gcc_phat)))
    score = float(scores[peak])
    if len(scores) > 2:
        lo, hi = max(0, peak - SAMPLE_RATE // 2), min(len(scores), peak + SAMPLE_RATE // 2)
        second = float(np.max(np.concatenate((scores[:lo], scores[hi:]))) if lo > 0 or hi < len(scores) else 0)
    else:
        second = 0
    confidence = max(0.0, min(1.0, (score - max(0, second)) / max(0.01, 1 - max(0, second))))
    return peak / SAMPLE_RATE, confidence


def _probe(path: Path) -> dict[str, Any]:
    metadata = probe_media(path)
    data = subprocess.run([tool_path("ffprobe"), "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=r_frame_rate,avg_frame_rate", "-of", "json", str(path)], capture_output=True, text=True, timeout=60)
    video = (json.loads(data.stdout).get("streams") or [{}])[0] if data.returncode == 0 else {}
    def rate(value: str | None) -> float | None:
        try:
            a, b = (value or "").split("/")
            return float(a) / float(b) if float(b) else None
        except (ValueError, ZeroDivisionError):
            return None
    nominal, average = rate(video.get("r_frame_rate")), rate(video.get("avg_frame_rate"))
    vfr = bool(nominal and average and abs(nominal - average) / nominal > 0.005)
    return {**metadata, "sample_rate_warning": bool(metadata.get("has_audio") and metadata.get("streams") and _audio_rate(path) not in {None, 48000}), "audio_sample_rate_hz": _audio_rate(path), "vfr_warning": vfr, "nominal_fps": nominal, "average_fps": average}


def _audio_rate(path: Path) -> int | None:
    result = subprocess.run([tool_path("ffprobe"), "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=sample_rate", "-of", "json", str(path)], capture_output=True, text=True, timeout=60)
    if result.returncode:
        return None
    try:
        return int(json.loads(result.stdout)["streams"][0]["sample_rate"])
    except (ValueError, KeyError, IndexError, TypeError):
        return None


def analyze_sync(assets: list[dict[str, Any]], master_asset_id: str, *, max_search_seconds: float = MAX_SEARCH_SECONDS, cache_dir: Path | None = None, correct_drift: bool = False) -> dict[str, Any]:
    import numpy as np
    if len(assets) < 2:
        raise ValueError("Sync analysis needs at least two imported media files.")
    by_id = {item["id"]: item for item in assets}
    if master_asset_id not in by_id:
        raise ValueError("Choose a master audio asset from this project.")
    probed = {asset_id: _probe(Path(asset["original_path"])) for asset_id, asset in by_id.items()}
    normalized_paths = {asset_id: normalize_audio_48k(Path(by_id[asset_id]["original_path"]), cache_dir) for asset_id, info in probed.items() if info.get("has_audio")}
    master = by_id[master_asset_id]
    master_info = probed[master_asset_id]
    if not master_info.get("has_audio"):
        raise ValueError("The selected master media has no audio stream.")
    duration = float(master_info.get("duration") or 0)
    project_fps = next((probed[item["id"]].get("average_fps") or probed[item["id"]].get("nominal_fps") for item in assets if item["media_kind"] == "video" and (probed[item["id"]].get("average_fps") or probed[item["id"]].get("nominal_fps"))), 0)
    targets = sorted(set([min(15.0, max(0, duration - WINDOW_SECONDS)), max(0, duration / 2 - WINDOW_SECONDS / 2), max(0, duration - WINDOW_SECONDS - 1)]))
    master_samples = [_audio(normalized_paths[master_asset_id], timestamp, WINDOW_SECONDS) for timestamp in targets]
    clips = []
    for asset_id, asset in by_id.items():
        info = probed[asset_id]
        base = {"asset_id": asset_id, "filename": asset["filename"], "duration_seconds": info.get("duration"), "audio_sample_rate_hz": info.get("audio_sample_rate_hz"), "source_sample_rate_warning": info.get("sample_rate_warning", False), "sample_rate_warning": False, "normalized_audio_path": str(normalized_paths[asset_id]) if asset_id in normalized_paths else None, "normalization_applied": asset_id in normalized_paths and info.get("audio_sample_rate_hz") not in {None, 48000}, "vfr_warning": info.get("vfr_warning", False), "nominal_fps": info.get("nominal_fps"), "average_fps": info.get("average_fps")}
        if asset_id == master_asset_id:
            clips.append({**base, "offset_seconds": 0.0, "offset_ms": 0.0, "offset_frames": 0.0, "confidence": 1.0, "drift_ppm": 0.0, "drift_ms_per_hour": 0.0, "manual_review_required": False, "samples": []})
            continue
        if not info.get("has_audio"):
            clips.append({**base, "offset_seconds": None, "confidence": 0.0, "manual_review_required": True, "reason": "No audio track available for waveform matching."})
            continue
        offsets, confidences = [], []
        candidate_duration = float(info.get("duration") or 0)
        for timestamp, master_sample in zip(targets, master_samples):
            candidate_start = max(0, timestamp - max_search_seconds)
            candidate_length = min(WINDOW_SECONDS + max_search_seconds * 2, max(0, candidate_duration - candidate_start))
            if candidate_length < WINDOW_SECONDS:
                offsets.append(float("nan")); confidences.append(0.0); continue
            candidate_sample = _audio(normalized_paths[asset_id], candidate_start, candidate_length)
            lag, confidence = _match(master_sample, candidate_sample)
            offsets.append(timestamp - (candidate_start + lag))
            confidences.append(confidence)
        good = [index for index, value in enumerate(offsets) if math.isfinite(value)]
        average_offset = float(np.median([offsets[index] for index in good])) if good else None
        confidence = float(np.median([confidences[index] for index in good])) if good else 0.0
        start_offset, end_offset = (offsets[good[0]], offsets[good[-1]]) if len(good) > 1 else (average_offset, average_offset)
        elapsed = targets[good[-1]] - targets[good[0]] if len(good) > 1 else 0.0
        raw_drift = ((end_offset - start_offset) / elapsed * 1_000_000) if elapsed > 0 else 0.0
        raw_drift_ms_per_hour = raw_drift * 3.6
        fps = info.get("average_fps") or info.get("nominal_fps") or project_fps
        low_confidence = confidence < 0.20 or average_offset is None
        impossible_drift = abs(raw_drift_ms_per_hour) > 5000.0
        drift_invalid = low_confidence or impossible_drift
        drift = None if drift_invalid else raw_drift
        drift_ms_per_hour = None if drift_invalid else raw_drift_ms_per_hour
        drift_warning = drift_invalid or (drift is not None and abs(drift) > 50)
        unreliable_reason = (
            "Could not reliably match audio — check that both files are from the same take, or use embedded video audio."
            if drift_invalid
            else None
        )
        corrected_path = (
            normalize_audio_48k(normalized_paths[asset_id], cache_dir, drift)
            if correct_drift and not drift_invalid and drift is not None and abs(drift) > 50
            else None
        )
        clips.append({
            **base,
            "offset_seconds": average_offset,
            "offset_ms": average_offset * 1000 if average_offset is not None else None,
            "offset_frames": average_offset * fps if average_offset is not None else None,
            "confidence": confidence,
            "drift_ppm": drift,
            "drift_ms_per_hour": drift_ms_per_hour,
            "drift_invalid": drift_invalid,
            "manual_review_required": confidence < 0.25 or average_offset is None or drift_invalid,
            "drift_warning": drift_warning,
            "reason": unreliable_reason,
            "drift_corrected_audio_path": str(corrected_path) if corrected_path else None,
            "drift_correction_applied_to_original": False,
            "samples": [{"master_time_seconds": targets[index], "offset_seconds": offsets[index], "confidence": confidences[index]} for index in good],
        })
    return {"master_asset_id": master_asset_id, "sample_rate_hz": SAMPLE_RATE, "method": "offline normalized FFT cross-correlation", "max_search_seconds": max_search_seconds, "clips": clips, "warning": "Offsets are proposals. Review low-confidence clips manually before using them in an edit."}

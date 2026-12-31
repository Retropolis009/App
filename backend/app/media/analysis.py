import math
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from app.media.probe import tool_path


def run_ffmpeg(arguments: list[str], duration: float | None = None, on_progress: Callable[[int], None] | None = None, on_line: Callable[[str], None] | None = None) -> str:
    """Run FFmpeg and report measured output-time progress when duration is known."""
    process = subprocess.Popen([tool_path("ffmpeg"), "-hide_banner", "-progress", "pipe:1", "-nostats", *arguments], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    timed_out = threading.Event()
    timer = threading.Timer(3600, lambda: (timed_out.set(), process.kill() if process.poll() is None else None))
    timer.daemon = True
    timer.start()
    tail: list[str] = []
    last_percent = -1
    assert process.stdout is not None
    try:
        for line in process.stdout:
            clean = line.rstrip()
            if clean:
                tail.append(clean)
                if len(tail) > 80: tail.pop(0)
                if on_line:
                    on_line(clean)
            if duration and duration > 0 and on_progress and clean.startswith("out_time_ms="):
                try:
                    elapsed_seconds = int(clean.split("=", 1)[1]) / 1_000_000
                    percent = max(0, min(99, math.floor(elapsed_seconds * 100 / duration)))
                    if percent != last_percent:
                        last_percent = percent
                        on_progress(percent)
                except ValueError:
                    pass
        code = process.wait()
    finally:
        timer.cancel()
    if timed_out.is_set():
        raise RuntimeError("FFmpeg operation exceeded the 60 minute processing limit.")
    output = "\n".join(tail)
    if code:
        progress_prefixes = (
            "frame=", "fps=", "stream_", "bitrate=", "total_size=",
            "out_time", "dup_frames=", "drop_frames=", "speed=", "progress=",
        )
        non_progress = [line for line in tail if not line.startswith(progress_prefixes)]
        summary = "\n".join(non_progress).strip() or f"FFmpeg failed with exit code {code}."
        raise RuntimeError(summary[-1200:])
    return output


def extract_audio(source: Path, output: Path, duration: float | None = None, on_progress: Callable[[int], None] | None = None) -> Path:
    output.parent.mkdir(parents=True, exist_ok=True)
    try:
        run_ffmpeg(["-y", "-i", str(source), "-vn", "-ac", "2", "-ar", "16000", "-c:a", "pcm_s16le", str(output)], duration, on_progress)
    except Exception:
        output.unlink(missing_ok=True)
        raise
    return output


def detect_scenes(source: Path, threshold: float = 0.35, duration: float | None = None, on_progress: Callable[[int], None] | None = None) -> dict[str, Any]:
    output = run_ffmpeg(["-hide_banner", "-i", str(source), "-filter:v", f"select='gt(scene,{threshold})',showinfo", "-f", "null", "-"], duration, on_progress)
    import re
    timestamps = [float(x) for x in re.findall(r"pts_time:([0-9.]+)", output)]
    return {"method": "ffmpeg_scene_filter", "threshold": threshold, "scene_changes_seconds": timestamps}


def extract_keyframes(source: Path, output_dir: Path, threshold: float = 0.35, duration: float | None = None, on_progress: Callable[[int], None] | None = None) -> list[str]:
    output_dir.mkdir(parents=True, exist_ok=True)
    pattern = str(output_dir / "keyframe-%04d.jpg")
    run_ffmpeg(["-y", "-i", str(source), "-vf", f"select='gt(scene,{threshold})',scale=480:-2:out_range=full,format=yuvj420p", "-fps_mode", "vfr", "-pix_fmt", "yuvj420p", pattern], duration, on_progress)
    return [str(p) for p in sorted(output_dir.glob("keyframe-*.jpg"))]


def extract_frame(source: Path, output: Path, timestamp: float) -> Path:
    """Extract one supplemental representative frame locally with FFmpeg."""
    output.parent.mkdir(parents=True, exist_ok=True)
    run_ffmpeg(["-y", "-ss", f"{max(0.0, timestamp):.6f}", "-i", str(source), "-frames:v", "1", "-vf", "scale=480:-2:out_range=full,format=yuvj420p", "-pix_fmt", "yuvj420p", "-q:v", "4", str(output)])
    if not output.is_file() or output.stat().st_size == 0:
        raise RuntimeError("FFmpeg could not extract the opening scene frame.")
    return output


def detect_silence(source: Path, duration: float | None = None, threshold_db: int = -35, minimum_seconds: float = 0.35, on_progress: Callable[[int], None] | None = None) -> dict[str, Any]:
    """Detect low-energy spans locally; non-silent gaps are only speech candidates."""
    import re

    silences: list[dict[str, float]] = []
    open_start: float | None = None
    pattern = re.compile(r"silence_(start|end):\s*([0-9.]+)(?:\s*\|\s*silence_duration:\s*([0-9.]+))?")

    def read_line(line: str) -> None:
        nonlocal open_start
        match = pattern.search(line)
        if not match:
            return
        kind, time_value, length = match.groups()
        timestamp = float(time_value)
        if kind == "start":
            open_start = timestamp
        elif open_start is not None:
            end = timestamp
            silences.append({"start_seconds": open_start, "end_seconds": end, "duration_seconds": max(0.0, end - open_start)})
            open_start = None

    run_ffmpeg(["-i", str(source), "-af", f"silencedetect=noise={threshold_db}dB:d={minimum_seconds}", "-f", "null", "-"], duration, on_progress, read_line)
    if open_start is not None and duration is not None and duration >= open_start:
        silences.append({"start_seconds": open_start, "end_seconds": float(duration), "duration_seconds": float(duration) - open_start})

    speech: list[dict[str, float]] = []
    cursor = 0.0
    for silence in silences:
        if silence["start_seconds"] > cursor:
            speech.append({"start_seconds": cursor, "end_seconds": silence["start_seconds"], "duration_seconds": silence["start_seconds"] - cursor})
        cursor = max(cursor, silence["end_seconds"])
    if duration is not None and duration > cursor:
        speech.append({"start_seconds": cursor, "end_seconds": float(duration), "duration_seconds": float(duration) - cursor})
    return {"method": "ffmpeg_silencedetect", "threshold_db": threshold_db, "minimum_silence_seconds": minimum_seconds, "silence_intervals": silences, "speech_candidates": speech}

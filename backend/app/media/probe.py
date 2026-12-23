import json
import os
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path
from typing import Any


def tool_path(name: str) -> str:
    configured = os.getenv(name.upper())
    executable_name = f"{name}.exe" if os.name == "nt" else name
    result = configured or shutil.which(name) or shutil.which(executable_name)
    if not result and os.name == "nt" and os.getenv("LOCALAPPDATA"):
        packages = Path(os.environ["LOCALAPPDATA"]) / "Microsoft" / "WinGet" / "Packages"
        for package in sorted(packages.glob("Gyan.FFmpeg*")):
            candidates = sorted(package.glob(f"*/bin/{executable_name}"))
            if candidates:
                result = str(candidates[-1])
                break
    if not result:
        raise RuntimeError(f"{name} was not found on PATH or in the standard Gyan WinGet install location. Install FFmpeg and FFprobe or configure {name.upper()}.")
    return result


@lru_cache(maxsize=2)
def tool_status(name: str) -> dict[str, Any]:
    try:
        executable = tool_path(name)
        result = subprocess.run([executable, "-version"], capture_output=True, text=True, timeout=10)
        first_line = (result.stdout or result.stderr).splitlines()
        if result.returncode:
            return {"available": False, "path": executable, "version": None, "error": (result.stderr.strip() or f"{name} returned exit code {result.returncode}")[-500:]}
        return {"available": True, "path": executable, "version": first_line[0] if first_line else "version unavailable", "error": None}
    except Exception as e:
        return {"available": False, "path": None, "version": None, "error": str(e)}


def probe_media(path: Path) -> dict[str, Any]:
    output = subprocess.run([tool_path("ffprobe"), "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)], capture_output=True, text=True, timeout=60)
    if output.returncode:
        raise RuntimeError((output.stderr.strip() or "FFprobe could not read this file.")[-1200:])
    data = json.loads(output.stdout)
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), {})
    audio = next((s for s in streams if s.get("codec_type") == "audio"), {})
    fmt = data.get("format", {})
    try:
        numerator, denominator = video.get("avg_frame_rate", "0/1").split("/", 1)
        rate = float(numerator) / float(denominator) if video and float(denominator) else None
    except (ValueError, ZeroDivisionError, AttributeError):
        rate = None
    return {"filename": path.name, "location": str(path), "format": fmt.get("format_name"), "duration": _number(fmt.get("duration")), "timeline_start_seconds": _number(fmt.get("start_time")) or 0.0, "audio_start_seconds": _number(audio.get("start_time")) if audio else None, "width": video.get("width"), "height": video.get("height"), "frame_rate": rate, "video_codec": video.get("codec_name"), "audio_codec": audio.get("codec_name"), "audio_channels": audio.get("channels"), "file_size": path.stat().st_size, "has_video": bool(video), "has_audio": bool(audio), "streams": [{"type": s.get("codec_type"), "codec": s.get("codec_name"), "duration": _number(s.get("duration")), "start_time": _number(s.get("start_time"))} for s in streams]}


def _number(value: Any) -> float | None:
    try: return float(value)
    except (TypeError, ValueError): return None

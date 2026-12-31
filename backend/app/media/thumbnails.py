import hashlib
import subprocess
from pathlib import Path
from typing import Any

from app.media.probe import tool_path


def generate_thumbnail(source: Path, output_dir: Path, asset_id: str, metadata: dict[str, Any]) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    fingerprint = hashlib.sha256(f"{source.resolve()}:{source.stat().st_size}:{source.stat().st_mtime_ns}".encode()).hexdigest()
    target = output_dir / f"{asset_id}-{fingerprint[:12]}.jpg"
    if target.is_file() and target.stat().st_size:
        return target
    duration = metadata.get("duration") or 0
    timestamp = max(0.1, min(float(duration) * .15, 30))
    result = subprocess.run([tool_path("ffmpeg"), "-y", "-ss", str(timestamp), "-i", str(source), "-frames:v", "1", "-vf", "scale=480:-2:out_range=full,format=yuvj420p", "-pix_fmt", "yuvj420p", "-q:v", "4", str(target)], capture_output=True, text=True, timeout=120)
    if result.returncode or not target.exists():
        raise RuntimeError((result.stderr.strip() or "FFmpeg could not generate a thumbnail.")[-1200:])
    return target

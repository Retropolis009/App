"""Local FFmpeg renderer for approved short-form edits."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from app.media.analysis import run_ffmpeg
from app.media.probe import probe_media

FORMATS = {"9:16": (1080, 1920), "1:1": (1080, 1080), "16:9": (1920, 1080)}
AUDIO_EXTENSIONS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".wma", ".aiff"}


def render_approved_plan(
    plan: dict[str, Any],
    asset_paths: dict[str, str],
    transcripts: dict[str, dict[str, Any]],
    output_path: Path,
    settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    options = settings or {}
    warnings: list[str] = []
    ratio = str(options.get("aspect_ratio") or plan.get("interpretation", {}).get("aspect_ratio") or plan.get("export_settings", {}).get("aspect_ratio") or "9:16")
    if ratio not in FORMATS:
        ratio = "9:16"
        warnings.append("The plan used an unsupported output ratio; rendered as 9:16.")
    width, height = FORMATS[ratio]
    fps = min(60.0, max(1.0, float(plan.get("export_settings", {}).get("frame_rate") or 30.0)))
    clips: list[dict[str, Any]] = []
    for key in ("intro_path",):
        path = _existing_file(options.get(key), "intro clip", warnings)
        if path:
            metadata = _optional_metadata(path, "intro clip", warnings)
            if not metadata:
                path = None
        if path:
            if not metadata.get("has_video"):
                warnings.append("The selected intro has no video stream and was skipped.")
            elif metadata.get("duration"):
                clips.append({"path": path, "start": 0.0, "end": float(metadata["duration"]), "asset_id": None, "kind": "intro", "has_audio": bool(metadata.get("has_audio"))})
            else:
                warnings.append("The selected intro has no readable duration and was skipped.")

    for segment in plan.get("segments", []):
        source_id = str(segment.get("source_asset_id") or "")
        source_path = Path(asset_paths.get(source_id, ""))
        start, end = float(segment.get("source_in_seconds") or 0), float(segment.get("source_out_seconds") or 0)
        if not source_path.is_file() or end <= start:
            raise ValueError(f"Plan segment {segment.get('segment_id', '')} has a missing source or invalid trim range.")
        source_metadata = probe_media(source_path)
        if not source_metadata.get("has_video"):
            raise ValueError(f"Plan segment {segment.get('segment_id', '')} points to an audio-only source; Auto-Render needs video clips.")
        if source_metadata.get("duration") is not None and end > float(source_metadata["duration"]) + 0.1:
            raise ValueError(f"Plan segment {segment.get('segment_id', '')} ends beyond its source clip duration.")
        clips.append({"path": source_path, "start": start, "end": end, "asset_id": source_id, "kind": "plan", "has_audio": bool(source_metadata.get("has_audio"))})
    if not clips:
        raise ValueError("The approved plan contains no renderable clips.")

    for key in ("outro_path",):
        path = _existing_file(options.get(key), "outro clip", warnings)
        if path:
            metadata = _optional_metadata(path, "outro clip", warnings)
            if not metadata:
                path = None
        if path:
            if not metadata.get("has_video"):
                warnings.append("The selected outro has no video stream and was skipped.")
            elif metadata.get("duration"):
                clips.append({"path": path, "start": 0.0, "end": float(metadata["duration"]), "asset_id": None, "kind": "outro", "has_audio": bool(metadata.get("has_audio"))})
            else:
                warnings.append("The selected outro has no readable duration and was skipped.")

    durations = [clip["end"] - clip["start"] for clip in clips]
    total_duration = sum(durations)
    if total_duration <= 0:
        raise ValueError("The approved plan has no positive render duration.")

    music_mode = str(options.get("music_mode") or "none")
    if music_mode not in {"none", "duck", "overlay"}:
        warnings.append("Unknown music mode was ignored.")
        music_mode = "none"
    music_path = _resolve_music(options.get("music_path"), warnings) if music_mode != "none" else None
    if music_mode != "none" and not music_path:
        if not options.get("music_path"):
            warnings.append("Choose an audio file or studio music folder to use the selected music mode.")
        music_mode = "none"
    lut_path = _existing_file(options.get("lut_path"), "color LUT", warnings)
    sfx_path = _existing_file(options.get("sfx_path"), "SFX cue", warnings)
    if sfx_path:
        sfx_metadata = _optional_metadata(sfx_path, "SFX cue", warnings)
        if not sfx_metadata or not sfx_metadata.get("has_audio"):
            if sfx_metadata:
                warnings.append("The selected SFX cue has no audio stream and was skipped.")
            sfx_path = None
    source_gain = min(0.15, max(0.0, float(options.get("overlay_source_gain", 0.08))))
    normalize_audio = bool(options.get("normalize_audio", True))
    normalize_active = normalize_audio and (any(clip.get("has_audio") for clip in clips) or bool(music_path) or bool(sfx_path))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_output = output_path.with_name(f"{output_path.stem}.partial.mp4")
    temporary_output.unlink(missing_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix="thepod-render-") as temporary_directory:
            temporary = Path(temporary_directory)
            args: list[str] = ["-y", "-loglevel", "error"]
            for clip in clips:
                args.extend(["-i", str(clip["path"])])
            music_index: int | None = None
            if music_path:
                args.extend(["-stream_loop", "-1", "-i", str(music_path)])
                music_index = len(clips)
            sfx_indexes: list[tuple[int, float]] = []
            if sfx_path:
                cut_time = 0.0
                for index, duration in enumerate(durations):
                    if index > 0:
                        cut_time += durations[index - 1]
                    args.extend(["-i", str(sfx_path)])
                    sfx_indexes.append((len(clips) + (1 if music_path else 0) + index, cut_time))

            filters: list[str] = []
            concat_inputs: list[str] = []
            timeline_starts: list[float] = []
            elapsed = 0.0
            for index, (clip, duration) in enumerate(zip(clips, durations)):
                timeline_starts.append(elapsed)
                elapsed += duration
                zoom = 1.12 if options.get("punch_in_zooms") and index % 2 == 1 else 1.0
                scaled_width, scaled_height = int(width * zoom), int(height * zoom)
                video_filter = f"[{index}:v:0]trim=start={clip['start']:.6f}:end={clip['end']:.6f},setpts=PTS-STARTPTS,scale={scaled_width}:{scaled_height}:force_original_aspect_ratio=increase,crop={width}:{height},setsar=1,fps={fps:.6f}"
                if lut_path:
                    video_filter += f",lut3d=file='{_filter_path(lut_path)}'"
                filters.append(video_filter + f",format=yuv420p[v{index}]")
                metadata = probe_media(clip["path"])
                if metadata.get("has_audio"):
                    audio_filter = f"[{index}:a:0]atrim=start={clip['start']:.6f}:end={clip['end']:.6f},asetpts=PTS-STARTPTS,aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[a{index}]"
                else:
                    audio_filter = f"anullsrc=r=48000:cl=stereo,atrim=duration={duration:.6f}[a{index}]"
                filters.append(audio_filter)
                concat_inputs.extend([f"[v{index}]", f"[a{index}]"])
            filters.append("".join(concat_inputs) + f"concat=n={len(clips)}:v=1:a=1[basev][basea]")

            audio_chain = "[basea]"
            if normalize_active:
                filters.append("[basea]highpass=f=80,acompressor=threshold=-18dB:ratio=2.2:attack=20:release=250[speech]")
                audio_chain = "[speech]"
            if music_path and music_index is not None:
                fade = max(0.01, min(2.0, total_duration / 5))
                music_filters = f"[{music_index}:a:0]atrim=duration={total_duration:.6f},asetpts=PTS-STARTPTS,afade=t=in:st=0:d={fade:.3f},afade=t=out:st={max(0.0, total_duration - fade):.3f}:d={fade:.3f}[music]"
                filters.append(music_filters)
                if music_mode == "duck":
                    filters.append(f"[music]{audio_chain}sidechaincompress=threshold=0.035:ratio=8:attack=20:release=500[ducked];{audio_chain}[ducked]amix=inputs=2:duration=first:dropout_transition=2[mixed]")
                else:
                    filters.append(f"{audio_chain}volume={source_gain:.4f}[sourcequiet];[sourcequiet][music]amix=inputs=2:duration=first:dropout_transition=2[mixed]")
                audio_chain = "[mixed]"
            if sfx_indexes:
                sfx_labels: list[str] = []
                for index, (input_index, cut_time) in enumerate(sfx_indexes):
                    remaining = max(0.01, total_duration - cut_time)
                    delay_ms = int(round(cut_time * 1000))
                    filters.append(f"[{input_index}:a:0]atrim=duration={min(1.0, remaining):.6f},asetpts=PTS-STARTPTS,volume=0.16,adelay={delay_ms}|{delay_ms}[sfx{index}]")
                    sfx_labels.append(f"[sfx{index}]")
                filters.append(audio_chain + "".join(sfx_labels) + f"amix=inputs={len(sfx_labels) + 1}:duration=first:normalize=0:dropout_transition=0[withsfx]")
                audio_chain = "[withsfx]"
            if normalize_active:
                filters.append(f"{audio_chain}loudnorm=I=-14:TP=-1.5:LRA=11[finala]")
                audio_chain = "[finala]"

            args.extend(["-filter_complex", ";".join(filters), "-map", "[basev]", "-map", audio_chain, "-t", f"{total_duration:.6f}", "-r", str(fps), "-c:v", "libx264", "-preset", "medium", "-crf", "19", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", str(temporary_output)])
            try:
                run_ffmpeg(args, duration=total_duration)
            except RuntimeError as error:
                message = str(error)
                if normalize_active and ("NaN" in message or "Inf" in message):
                    fallback_options = {**options, "normalize_audio": False}
                    fallback = render_approved_plan(plan, asset_paths, transcripts, output_path, fallback_options)
                    fallback["warnings"].append("Audio normalization was skipped because the source contained no measurable sound.")
                    return fallback
                raise
            if not temporary_output.is_file() or temporary_output.stat().st_size == 0:
                raise RuntimeError("FFmpeg did not produce a finished MP4 file.")
            temporary_output.replace(output_path)
        rendered_metadata = probe_media(output_path)
        rendered_duration = float(rendered_metadata.get("duration") or total_duration)
        return {"output_path": str(output_path), "duration_s": rendered_duration, "warnings": warnings}
    except Exception:
        temporary_output.unlink(missing_ok=True)
        output_path.unlink(missing_ok=True)
        raise


def _existing_file(value: Any, label: str, warnings: list[str]) -> Path | None:
    if not value:
        return None
    path = Path(str(value)).expanduser()
    if path.is_file():
        return path.resolve()
    warnings.append(f"The selected {label} was not found and was skipped.")
    return None


def _resolve_music(value: Any, warnings: list[str]) -> Path | None:
    if not value:
        return None
    path = Path(str(value)).expanduser()
    if path.is_file():
        candidates = [path] if path.suffix.lower() in AUDIO_EXTENSIONS else []
    elif path.is_dir():
        candidates = sorted(item for item in path.rglob("*") if item.is_file() and item.suffix.lower() in AUDIO_EXTENSIONS)
    else:
        candidates = []
    for candidate in candidates:
        metadata = _optional_metadata(candidate, "music file", warnings)
        if metadata and metadata.get("has_audio"):
            return candidate.resolve()
    warnings.append("The selected music file or folder had no readable audio track and was skipped.")
    return None


def _optional_metadata(path: Path, label: str, warnings: list[str]) -> dict[str, Any] | None:
    try:
        return probe_media(path)
    except Exception:
        warnings.append(f"The selected {label} could not be read and was skipped.")
        return None


def _filter_path(path: Path) -> str:
    return str(path).replace("\\", "/").replace(":", r"\:").replace("'", r"\'").replace(",", r"\,").replace("[", r"\[").replace("]", r"\]")



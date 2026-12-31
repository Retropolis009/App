"""Local FFmpeg renderer for approved short-form edits."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from app.media.analysis import run_ffmpeg
from app.media.probe import probe_media

FORMATS = {"9:16": (1080, 1920), "1:1": (1080, 1080), "16:9": (1920, 1080)}
AUDIO_EXTENSIONS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".wma", ".aiff"}
MODELS_DIR = Path(__file__).resolve().parent / "models"


def build_noise_reduction_filter(strength: str, warnings: list[str]) -> tuple[str, str]:
    """Return (ffmpeg_audio_filter, backend_label) for offline voice isolation."""
    level = strength if strength in {"light", "medium", "strong"} else "medium"
    model_cb = MODELS_DIR / "rnnoise-cb.rnnn"
    model_sh = MODELS_DIR / "rnnoise-sh.rnnn"
    chosen_model = model_sh if level == "strong" and model_sh.is_file() else model_cb
    if chosen_model.is_file():
        model_arg = _filter_path(chosen_model)
        if level == "light":
            return f"highpass=f=80,arnndn=m='{model_arg}':mix=0.6", "ffmpeg-arnndn-rnnoise"
        if level == "strong":
            return (
                f"highpass=f=80,arnndn=m='{model_arg}':mix=1.0,"
                "afftdn=nr=14:nf=-28:tn=1,lowpass=f=10000,"
                "agate=threshold=0.018:ratio=4:attack=10:release=180",
                "ffmpeg-arnndn-rnnoise",
            )
        return (
            f"highpass=f=80,arnndn=m='{model_arg}':mix=0.85,"
            "lowpass=f=12000,agate=threshold=0.012:ratio=2.5:attack=10:release=160",
            "ffmpeg-arnndn-rnnoise",
        )
    warnings.append("RNNoise model file not found; fell back to FFmpeg afftdn noise reduction.")
    return (
        "highpass=f=80,lowpass=f=10000,afftdn=nr=22:nf=-25:tn=1,"
        "agate=threshold=0.015:ratio=4:attack=10:release=180",
        "ffmpeg-afftdn",
    )


def detect_face_crop_percent(path: Path, aspect_ratio: str, start_s: float = 0.0, end_s: float | None = None) -> float | None:
    """Return the horizontal crop position that centers sampled Haar face detections."""
    try:
        import cv2
    except ImportError:
        return None
    if aspect_ratio not in {"9:16", "1:1"}:
        return None
    capture = cv2.VideoCapture(str(path))
    try:
        if not capture.isOpened():
            return None
        frame_width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
        frame_height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
        fps = float(capture.get(cv2.CAP_PROP_FPS) or 0.0)
        frame_count = float(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0.0)
        if frame_width <= 0 or frame_height <= 0:
            return None
        duration = frame_count / fps if fps > 0 and frame_count > 0 else None
        sample_start = max(0.0, float(start_s))
        sample_end = min(float(end_s), duration) if end_s is not None and duration else (float(end_s) if end_s is not None else duration)
        if sample_end is None or sample_end <= sample_start:
            return None
        target_width, target_height = FORMATS[aspect_ratio]
        source_aspect = frame_width / frame_height
        target_aspect = target_width / target_height
        crop_width_fraction = min(1.0, target_aspect / source_aspect)
        if crop_width_fraction >= 0.999:
            return 50.0
        cascade_path = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
        cascade = cv2.CascadeClassifier(str(cascade_path))
        if cascade.empty():
            return None
        centers: list[float] = []
        sample_count = 7
        for sample_index in range(sample_count):
            sample_time = sample_start + (sample_end - sample_start) * ((sample_index + 0.5) / sample_count)
            capture.set(cv2.CAP_PROP_POS_MSEC, sample_time * 1000.0)
            ok, frame = capture.read()
            if not ok or frame is None:
                continue
            scale = min(1.0, 640.0 / max(1, frame.shape[1]))
            if scale < 1.0:
                frame = cv2.resize(frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            faces = cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(24, 24))
            if len(faces):
                x, _, width, _ = max(faces, key=lambda rect: rect[2] * rect[3])
                centers.append((float(x) + float(width) / 2.0) / float(gray.shape[1]))
        if not centers:
            return None
        centers.sort()
        center_fraction = centers[len(centers) // 2]
        available_fraction = 1.0 - crop_width_fraction
        return min(100.0, max(0.0, (center_fraction - crop_width_fraction / 2.0) / available_fraction * 100.0))
    except (OSError, ValueError, AttributeError, cv2.error):
        return None
    finally:
        capture.release()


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
        clips.append({
            "path": source_path,
            "start": start,
            "end": end,
            "asset_id": source_id,
            "kind": "plan",
            "has_audio": bool(source_metadata.get("has_audio")),
            "audio_path": Path(segment["audio_override_path"]) if segment.get("audio_override_path") else None,
            "audio_start": float(segment["audio_override_start"]) if segment.get("audio_override_start") is not None else None,
            "audio_end": float(segment["audio_override_end"]) if segment.get("audio_override_end") is not None else None,
            "muted_windows": list(segment.get("muted_windows") or []),
            "source_duration": float(source_metadata["duration"]) if source_metadata.get("duration") is not None else None,
        })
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
    normalize_active = normalize_audio and (any(clip.get("has_audio") or clip.get("audio_path") for clip in clips) or bool(music_path) or bool(sfx_path))
    reduce_background_noise = bool(options.get("reduce_background_noise", True)) and any(clip.get("has_audio") or clip.get("audio_path") for clip in clips)
    noise_strength = str(options.get("noise_reduction_strength") or "medium")
    noise_backend = "none"
    crop_x_percent = min(100.0, max(0.0, float(options.get("crop_x_percent", 50))))
    if options.get("auto_center_face", True) and ratio in {"9:16", "1:1"}:
        for clip_index, clip in enumerate(clips, start=1):
            detected_crop = detect_face_crop_percent(Path(clip["path"]), ratio, float(clip["start"]), float(clip["end"]))
            if detected_crop is None:
                warnings.append(f"Auto-centering did not detect a face in clip {clip_index}; used the manual crop position ({crop_x_percent:.0f}%).")
                clip["crop_x_percent"] = crop_x_percent
            else:
                warnings.append(f"Auto-centered clip {clip_index} at crop position {detected_crop:.1f}%.")
                clip["crop_x_percent"] = detected_crop
    else:
        for clip in clips:
            clip["crop_x_percent"] = crop_x_percent

    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_output = output_path.with_name(f"{output_path.stem}.partial.mp4")
    temporary_output.unlink(missing_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix="thepod-render-") as temporary_directory:
            temporary = Path(temporary_directory)
            args: list[str] = ["-y", "-loglevel", "error"]
            for clip in clips:
                args.extend(["-i", str(clip["path"])])
            extra_audio_inputs: dict[int, int] = {}
            next_input_index = len(clips)
            for index, clip in enumerate(clips):
                audio_override = clip.get("audio_path")
                if audio_override and Path(audio_override).is_file():
                    args.extend(["-i", str(audio_override)])
                    extra_audio_inputs[index] = next_input_index
                    next_input_index += 1
            music_index: int | None = None
            if music_path:
                args.extend(["-stream_loop", "-1", "-i", str(music_path)])
                music_index = next_input_index
                next_input_index += 1
            sfx_indexes: list[tuple[int, float]] = []
            if sfx_path:
                cut_time = 0.0
                for index, duration in enumerate(durations):
                    if index > 0:
                        cut_time += durations[index - 1]
                    args.extend(["-i", str(sfx_path)])
                    sfx_indexes.append((next_input_index, cut_time))
                    next_input_index += 1

            filters: list[str] = []
            concat_inputs: list[str] = []
            timeline_starts: list[float] = []
            elapsed = 0.0
            pre_denoise_filter = ""
            if reduce_background_noise:
                pre_denoise_filter, noise_backend = build_noise_reduction_filter(noise_strength, warnings)

            # Group audio input indices that share a source so RNNoise runs ONCE per full input stream
            audio_source_map: dict[int, list[int]] = {}
            for index, clip in enumerate(clips):
                metadata = probe_media(clip["path"])
                if index in extra_audio_inputs:
                    src_idx = extra_audio_inputs[index]
                    audio_source_map.setdefault(src_idx, []).append(index)
                elif metadata.get("has_audio"):
                    audio_source_map.setdefault(index, []).append(index)

            cleaned_audio_label: dict[int, str] = {}
            for src_idx, consumers in audio_source_map.items():
                base_label = f"[clean_src{src_idx}]"
                if pre_denoise_filter:
                    filters.append(f"[{src_idx}:a:0]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,{pre_denoise_filter}{base_label}")
                else:
                    filters.append(f"[{src_idx}:a:0]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo{base_label}")
                if len(consumers) == 1:
                    cleaned_audio_label[consumers[0]] = base_label
                else:
                    split_labels = [f"[clean_seg{c}]" for c in consumers]
                    filters.append(f"{base_label}asplit={len(consumers)}" + "".join(split_labels))
                    for c, lbl in zip(consumers, split_labels):
                        cleaned_audio_label[c] = lbl

            for index, (clip, duration) in enumerate(zip(clips, durations)):
                timeline_starts.append(elapsed)
                elapsed += duration
                zoom = 1.06 if options.get("punch_in_zooms") and index % 2 == 1 else 1.0
                scaled_width, scaled_height = int(width * zoom), int(height * zoom)
                crop_x = min(100.0, max(0.0, float(clip.get("crop_x_percent", crop_x_percent)))) / 100.0
                video_filter = f"[{index}:v:0]trim=start={clip['start']:.6f}:end={clip['end']:.6f},setpts=PTS-STARTPTS,scale={scaled_width}:{scaled_height}:force_original_aspect_ratio=increase,crop={width}:{height}:(iw-ow)*{crop_x:.4f}:(ih-oh)/2,setsar=1,fps={fps:.6f}"
                if lut_path:
                    video_filter += f",lut3d=file='{_filter_path(lut_path)}'"
                filters.append(video_filter + f",format=yuv420p[v{index}]")
                fade_filter = ""
                if duration > 0:
                    fade_d = min(0.035, duration / 4.0)
                    fade_out_start = max(0.0, duration - fade_d)
                    fade_filter = f",afade=t=in:st=0:d={fade_d:.4f},afade=t=out:st={fade_out_start:.6f}:d={fade_d:.4f}"
                mute_filters = ""
                for ms, me in clip.get("muted_windows") or []:
                    rel_s = max(0.0, float(ms) - float(clip["start"]))
                    rel_e = min(duration, float(me) - float(clip["start"]))
                    if rel_e > rel_s:
                        mute_filters += f",volume=enable='between(t,{rel_s:.4f},{rel_e:.4f})':volume=0"
                if index in cleaned_audio_label:
                    a_start = max(0.0, float(clip["audio_start"] if (index in extra_audio_inputs and clip.get("audio_start") is not None) else clip["start"]))
                    a_end = float(clip["audio_end"] if (index in extra_audio_inputs and clip.get("audio_end") is not None) else clip["end"])
                    if a_end <= a_start:
                        a_end = a_start + duration
                    audio_filter = f"{cleaned_audio_label[index]}atrim=start={a_start:.6f}:end={a_end:.6f},asetpts=PTS-STARTPTS,apad=whole_dur={duration:.6f},atrim=duration={duration:.6f}{mute_filters}{fade_filter}[a{index}]"
                else:
                    audio_filter = f"anullsrc=r=48000:cl=stereo,atrim=duration={duration:.6f}[a{index}]"
                filters.append(audio_filter)
                concat_inputs.extend([f"[v{index}]", f"[a{index}]"])

            filters.append("".join(concat_inputs) + f"concat=n={len(clips)}:v=1:a=1[rawv][basea]")
            final_fade_out_st = max(0.0, total_duration - 0.30)
            filters.append(f"[rawv]fade=t=in:st=0:d=0.15,fade=t=out:st={final_fade_out_st:.6f}:d=0.30[basev]")

            audio_chain = "[basea]"
            if normalize_active:
                filters.append(f"{audio_chain}acompressor=threshold=-18dB:ratio=2.2:attack=20:release=250,agate=threshold=0.008:ratio=1.8:attack=15:release=220[speech]")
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
                filters.append(f"{audio_chain}loudnorm=I=-14:TP=-1.5:LRA=11[norma]")
                audio_chain = "[norma]"
            filters.append(f"{audio_chain}afade=t=in:st=0:d=0.15,afade=t=out:st={final_fade_out_st:.6f}:d=0.30,apad=whole_dur={total_duration:.6f},atrim=duration={total_duration:.6f}[finala]")
            audio_chain = "[finala]"

            args.extend(["-filter_complex", ";".join(filters), "-map", "[basev]", "-map", audio_chain, "-t", f"{total_duration:.6f}", "-shortest", "-r", str(fps), "-c:v", "libx264", "-preset", "medium", "-crf", "19", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", str(temporary_output)])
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
        return {"output_path": str(output_path), "duration_s": rendered_duration, "warnings": warnings, "noise_reduction_backend": noise_backend}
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



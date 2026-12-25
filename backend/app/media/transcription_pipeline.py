"""Audio preparation, bounded uploads, timestamp stitching and pause linkage."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

from app.media.analysis import detect_silence, run_ffmpeg
from app.media.probe import probe_media
from app.media.transcription import TranscriptionProvider

UPLOAD_TARGET = 20 * 1024 * 1024


def srt_timestamp(seconds: float) -> str:
    """Format seconds using standard SRT HH:MM:SS,mmm timestamps."""
    milliseconds = max(0, round(float(seconds) * 1000))
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    whole_seconds, millis = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{whole_seconds:02d},{millis:03d}"


def transcript_to_srt(segments: list[dict[str, Any]]) -> str:
    """Serialize transcript segments as UTF-8-ready SRT text without changing Unicode text."""
    blocks: list[str] = []
    for segment in segments:
        text = str(segment.get("text") or "").strip()
        try:
            start, end = float(segment["start_seconds"]), float(segment["end_seconds"])
        except (KeyError, TypeError, ValueError):
            continue
        start = max(0.0, start)
        if not text or end <= start:
            continue
        blocks.append(f"{len(blocks) + 1}\n{srt_timestamp(start)} --> {srt_timestamp(end)}\n{text}")
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def transcribe_audio_file(
    audio_path: Path,
    chunk_dir: Path,
    provider: TranscriptionProvider,
    *,
    source_offset: float = 0.0,
    language: str | None = None,
    task: str | None = None,
    stage: Callable[[str, int | None, bool], None] | None = None,
) -> dict[str, Any]:
    metadata = probe_media(audio_path)
    duration = metadata.get("duration")
    if not duration or duration <= 0:
        raise RuntimeError("Could not determine extracted audio duration for transcription.")

    report = stage or (lambda _name, _percent, _known: None)
    report("Detecting pauses", 0, bool(duration))
    silence = detect_silence(audio_path, duration, on_progress=lambda pct: report("Detecting pauses", pct, True))
    chunks = _make_chunks(audio_path, chunk_dir, duration, silence["silence_intervals"])
    total = len(chunks)
    words: list[dict[str, Any]] = []
    segments: list[dict[str, Any]] = []
    texts: list[str] = []
    language_result: str | None = None
    completed_to = 0.0

    for index, (chunk_path, chunk_start, chunk_end) in enumerate(chunks, start=1):
        report(f"Transcribing chunk {index}/{total}", None, False)
        if task and provider.name == "faster-whisper":
            response = provider.transcribe_file(chunk_path, language, task)
        else:
            response = provider.transcribe_file(chunk_path, language)
        detected_languages = response.get("languages")
        language_result = language_result or response.get("language") or (detected_languages[0].get("code") if isinstance(detected_languages, list) and detected_languages and isinstance(detected_languages[0], dict) else None)
        local_words = response.get("words") if isinstance(response.get("words"), list) else []
        local_segments = response.get("segments") if isinstance(response.get("segments"), list) else []
        for entry in local_words:
            if not isinstance(entry, dict) or not isinstance(entry.get("start"), (int, float)) or not isinstance(entry.get("end"), (int, float)):
                continue
            item = {"text": str(entry.get("word", entry.get("text", ""))), "start_seconds": float(entry["start"]) + chunk_start + source_offset, "end_seconds": float(entry["end"]) + chunk_start + source_offset, "speaker_id": entry.get("speaker_id", entry.get("speaker"))}
            if not _duplicate_word(words, item):
                words.append(item)
        for entry in local_segments:
            if not isinstance(entry, dict) or not isinstance(entry.get("start"), (int, float)) or not isinstance(entry.get("end"), (int, float)):
                continue
            item = {"text": str(entry.get("text", "")).strip(), "start_seconds": float(entry["start"]) + chunk_start + source_offset, "end_seconds": float(entry["end"]) + chunk_start + source_offset, "speaker_id": entry.get("speaker_id", entry.get("speaker"))}
            if not _duplicate_segment(segments, item):
                segments.append(item)
        response_text = str(response.get("text", "")).strip()
        if response_text:
            texts.append(response_text)
        completed_to = max(completed_to, chunk_end)
        report(f"Transcribing chunk {index}/{total}", min(99, int(completed_to * 100 / duration)), True)

    words.sort(key=lambda item: item["start_seconds"])
    segments.sort(key=lambda item: item["start_seconds"])
    full_text = _text_from_words(words) if words else _stitch_texts(texts)
    if not full_text and segments:
        full_text = " ".join(segment["text"] for segment in segments).strip()

    silence["silence_intervals"] = [_offset_interval(item, source_offset) for item in silence["silence_intervals"]]
    silence["speech_candidates"] = [_offset_interval(item, source_offset) for item in silence["speech_candidates"]]
    _link_intervals(silence, words)
    return {"text": full_text, "segments": segments, "words": words, "language": language_result, "audio_analysis": silence, "provider": provider.name, "model": provider.model, "duration_seconds": duration}


def _make_chunks(audio_path: Path, chunk_dir: Path, duration: float, silences: list[dict[str, float]]) -> list[tuple[Path, float, float]]:
    if audio_path.stat().st_size <= UPLOAD_TARGET:
        return [(audio_path, 0.0, float(duration))]
    chunk_dir.mkdir(parents=True, exist_ok=True)
    bytes_per_second = audio_path.stat().st_size / duration
    max_duration = max(30.0, UPLOAD_TARGET / bytes_per_second * 0.92)
    ranges: list[tuple[float, float]] = []
    start = 0.0
    while start < duration:
        nominal_end = min(duration, start + max_duration)
        end = nominal_end
        if nominal_end < duration:
            choices = [
                (float(item["start_seconds"]) + float(item["end_seconds"])) / 2
                for item in silences
                if start + 20 <= (float(item["start_seconds"]) + float(item["end_seconds"])) / 2 <= nominal_end
            ]
            if choices:
                end = min(choices, key=lambda point: abs(point - nominal_end))
        if end <= start:
            raise RuntimeError("Could not create a positive-duration transcription chunk.")
        ranges.append((start, end))
        if end >= duration:
            break
        overlaps_silence = any(float(item["start_seconds"]) <= end <= float(item["end_seconds"]) for item in silences)
        start = end if overlaps_silence else max(start + 1.0, end - 0.8)

    result = []
    for index, (start, end) in enumerate(ranges, start=1):
        target = chunk_dir / f"chunk-{index:04d}.wav"
        run_ffmpeg(["-y", "-ss", f"{start:.6f}", "-i", str(audio_path), "-t", f"{end-start:.6f}", "-vn", "-ac", "2", "-ar", "16000", "-c:a", "pcm_s16le", str(target)])
        if target.stat().st_size > TranscriptionUploadLimit:
            raise RuntimeError(f"Prepared audio chunk {index} is larger than the transcription upload limit.")
        result.append((target, start, end))
    return result


TranscriptionUploadLimit = 25 * 1024 * 1024


def _duplicate_word(existing: list[dict[str, Any]], candidate: dict[str, Any]) -> bool:
    token = candidate["text"].strip().casefold()
    return any(
        previous["text"].strip().casefold() == token
        and abs(previous["start_seconds"] - candidate["start_seconds"]) <= 0.45
        and min(previous["end_seconds"], candidate["end_seconds"]) >= max(previous["start_seconds"], candidate["start_seconds"]) - 0.1
        for previous in existing[-80:]
    )


def _duplicate_segment(existing: list[dict[str, Any]], candidate: dict[str, Any]) -> bool:
    return any(previous["text"].casefold() == candidate["text"].casefold() and abs(previous["start_seconds"] - candidate["start_seconds"]) <= 0.75 for previous in existing[-20:])


def _text_from_words(words: list[dict[str, Any]]) -> str:
    output = ""
    for item in words:
        token = item["text"]
        if output and token and not token[0].isspace() and token[0] not in ",.!?;:%)]}":
            output += " "
        output += token
    return output.strip()


def _stitch_texts(texts: list[str]) -> str:
    result: list[str] = []
    for text in texts:
        words = text.split()
        overlap = 0
        for count in range(min(len(result), len(words), 20), 0, -1):
            left = [x.strip(".,!?;:").casefold() for x in result[-count:]]
            right = [x.strip(".,!?;:").casefold() for x in words[:count]]
            if left == right:
                overlap = count
                break
        result.extend(words[overlap:])
    return " ".join(result)


def _offset_interval(interval: dict[str, float], offset: float) -> dict[str, float]:
    return {**interval, "start_seconds": interval["start_seconds"] + offset, "end_seconds": interval["end_seconds"] + offset}


def _link_intervals(analysis: dict[str, Any], words: list[dict[str, Any]]) -> None:
    for interval in analysis["speech_candidates"]:
        interval["word_indexes"] = [index for index, word in enumerate(words) if word["end_seconds"] > interval["start_seconds"] and word["start_seconds"] < interval["end_seconds"]]
    for interval in analysis["silence_intervals"]:
        before = [index for index, word in enumerate(words) if word["end_seconds"] <= interval["start_seconds"]]
        after = [index for index, word in enumerate(words) if word["start_seconds"] >= interval["end_seconds"]]
        interval["previous_word_index"] = before[-1] if before else None
        interval["next_word_index"] = after[0] if after else None

import os
import subprocess
import shutil
import uuid
from pathlib import Path

import pytest

from app.media.analysis import detect_silence
from app.media.probe import tool_path
from app.media.transcription_pipeline import _make_chunks, UPLOAD_TARGET
from app.media.transcription import OpenAITranscriptionProvider, TranscriptionError


def test_provider_reports_missing_credentials_without_network_call() -> None:
    provider = OpenAITranscriptionProvider(api_key="")
    assert provider.configured is False
    assert provider.model == "whisper-1"
    with pytest.raises(TranscriptionError, match="Set OPENAI_API_KEY"):
        provider.transcribe_file(Path("does-not-need-to-exist.wav"))


def test_silence_intervals_are_detected_from_real_ffmpeg_audio() -> None:
    try:
        ffmpeg = tool_path("ffmpeg")
    except RuntimeError as error:
        pytest.skip(str(error))
    output = Path(os.environ["VIDEO_APP_DATA_DIR"]) / f"silence-check-{uuid.uuid4()}.wav"
    subprocess.run(
        [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono:d=1", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=16000:duration=1", "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono:d=1", "-filter_complex", "[0:a][1:a][2:a]concat=n=3:v=0:a=1[a]", "-map", "[a]", "-c:a", "pcm_s16le", str(output)],
        check=True, capture_output=True, timeout=30,
    )
    result = detect_silence(output, duration=3.0)
    assert len(result["silence_intervals"]) == 2
    assert abs(result["silence_intervals"][0]["start_seconds"]) < .05
    assert abs(result["speech_candidates"][0]["start_seconds"] - 1.0) < .1
    output.unlink(missing_ok=True)


def test_long_audio_is_split_into_upload_sized_ffmpeg_chunks() -> None:
    try:
        ffmpeg = tool_path("ffmpeg")
    except RuntimeError as error:
        pytest.skip(str(error))
    root = Path(os.environ["VIDEO_APP_DATA_DIR"]) / f"chunk-check-{uuid.uuid4()}"
    root.mkdir(parents=True)
    source = root / "long-sample.wav"
    chunks_dir = root / "chunks"
    try:
        subprocess.run([ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=16000:duration=335", "-ac", "2", "-c:a", "pcm_s16le", str(source)], check=True, capture_output=True, timeout=30)
        assert source.stat().st_size > UPLOAD_TARGET
        chunks = _make_chunks(source, chunks_dir, 335, [])
        assert len(chunks) == 2
        assert all(path.stat().st_size < 25 * 1024 * 1024 for path, _, _ in chunks)
        assert chunks[0][1] == 0 and chunks[1][1] < chunks[0][2]  # 0.8s boundary overlap preserves word context.
        assert chunks[-1][2] == 335
    finally:
        shutil.rmtree(root, ignore_errors=True)

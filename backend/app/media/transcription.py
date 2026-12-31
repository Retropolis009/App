"""Provider interface and OpenAI file-transcription adapter."""

import json
import logging
import mimetypes
import os
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from app.config import (FASTER_WHISPER_COMPUTE_TYPE, FASTER_WHISPER_DEVICE,
                        FASTER_WHISPER_MODEL, FASTER_WHISPER_TASK,
                        TRANSCRIPTION_LANGUAGE, load_local_env)
from app.media.probe import tool_path

load_local_env()
logger = logging.getLogger(__name__)


class TranscriptionProvider(Protocol):
    name: str
    model: str

    def transcribe_file(self, path: Path, language: str | None = None) -> dict[str, Any]: ...


class TranscriptionError(RuntimeError):
    """A provider/configuration error suitable for showing to the user."""


class OpenAITranscriptionProvider:
    name = "openai"
    endpoint = "https://api.openai.com/v1/audio/transcriptions"
    max_file_bytes = 25 * 1024 * 1024

    def __init__(self, api_key: str | None = None, model: str | None = None, timeout: int = 300):
        self.api_key = api_key if api_key is not None else os.getenv("OPENAI_API_KEY", "")
        self.model = model or os.getenv("OPENAI_TRANSCRIPTION_MODEL", "whisper-1")
        self.timeout = timeout

    @property
    def configured(self) -> bool:
        return bool(self.api_key.strip())

    def transcribe_file(self, path: Path, language: str | None = None, task: str | None = None) -> dict[str, Any]:
        language = language or TRANSCRIPTION_LANGUAGE or None
        if not self.configured:
            raise TranscriptionError("OpenAI transcription is not configured. Set OPENAI_API_KEY in Windows environment variables or the project .env file, then restart the desktop app.")
        if not path.is_file():
            raise TranscriptionError(f"Audio file is missing: {path}")
        if path.stat().st_size > self.max_file_bytes:
            raise TranscriptionError(f"Audio chunk exceeds the OpenAI 25 MB upload limit: {path.name}")

        fields: list[tuple[str, str]] = [("model", self.model)]
        if self.model == "gpt-4o-transcribe-diarize":
            fields.extend([("response_format", "diarized_json"), ("chunking_strategy", "auto")])
        elif self.model == "whisper-1":
            fields.extend([("response_format", "verbose_json"), ("timestamp_granularities[]", "segment"), ("timestamp_granularities[]", "word")])
        else:
            fields.append(("response_format", "json"))
        if language and self.model == "gpt-transcribe":
            fields.append(("languages[]", language))
        elif language:
            fields.append(("language", language))
        boundary = f"----MediaTranscription{uuid.uuid4().hex}"
        body = bytearray()
        for name, value in fields:
            body.extend(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode())
        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        body.extend(f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{path.name}\"\r\nContent-Type: {content_type}\r\n\r\n".encode())
        body.extend(path.read_bytes())
        body.extend(f"\r\n--{boundary}--\r\n".encode())
        request = Request(self.endpoint, data=bytes(body), headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": f"multipart/form-data; boundary={boundary}"}, method="POST")

        for attempt in range(3):
            try:
                with urlopen(request, timeout=self.timeout) as response:
                    payload = json.loads(response.read().decode("utf-8"))
                if not isinstance(payload, dict) or not isinstance(payload.get("text"), str):
                    raise TranscriptionError("OpenAI returned an unexpected transcription response.")
                if self.model not in {"whisper-1", "gpt-4o-transcribe-diarize"} and not payload.get("segments") and not payload.get("words"):
                    # Newer transcription models return text without timestamp fields. Keep
                    # the adapter usable by representing the whole upload as one timed segment.
                    # Local faster-whisper remains the option for word-accurate edit points.
                    try:
                        from app.media.probe import probe_media
                        duration = float((probe_media(path) or {}).get("duration") or 0.0)
                    except Exception:
                        duration = 0.0
                    if duration > 0 and payload.get("text"):
                        payload["segments"] = [{"start": 0.0, "end": duration, "text": payload["text"]}]
                return payload
            except HTTPError as error:
                detail = self._error_detail(error.read())
                if error.code in {429, 500, 502, 503, 504} and attempt < 2:
                    time.sleep(2 ** attempt)
                    continue
                if error.code == 401:
                    raise TranscriptionError("OpenAI rejected OPENAI_API_KEY. Check the key and restart the desktop app.") from error
                if error.code == 429:
                    raise TranscriptionError(f"OpenAI rate limit or quota error: {detail}") from error
                raise TranscriptionError(f"OpenAI transcription failed (HTTP {error.code}): {detail}") from error
            except (URLError, TimeoutError, OSError) as error:
                if attempt < 2:
                    time.sleep(2 ** attempt)
                    continue
                raise TranscriptionError(f"Could not reach the OpenAI transcription API after 3 attempts: {error}") from error
        raise TranscriptionError("OpenAI transcription failed after retries.")

    @staticmethod
    def _error_detail(data: bytes) -> str:
        try:
            payload = json.loads(data.decode("utf-8"))
            detail = payload.get("error", {}).get("message") or payload.get("detail")
            if detail:
                return str(detail)[:800]
        except (ValueError, AttributeError):
            pass
        return data.decode("utf-8", errors="replace")[:800] or "No error detail was returned."


class FasterWhisperProvider:
    """Optional local adapter with the same timestamped response contract."""
    name = "faster-whisper"

    def __init__(self):
        # large-v3-turbo gives materially stronger Urdu and Urdu-English code-switch accuracy than small.
        self.model = FASTER_WHISPER_MODEL
        self.device = FASTER_WHISPER_DEVICE or "auto"
        self.compute_type = FASTER_WHISPER_COMPUTE_TYPE or "int8"
        self.task = FASTER_WHISPER_TASK if FASTER_WHISPER_TASK in {"transcribe", "translate"} else "transcribe"
        self._loaded_model = None
        self._dll_directory_handles: list[Any] = []
        self._dll_search_prepared = False

    def _prepare_windows_cuda_dlls(self) -> None:
        if os.name != "nt" or self._dll_search_prepared:
            return
        site_packages = Path(sys.prefix) / "Lib" / "site-packages"
        directories = [site_packages / "nvidia" / package / "bin" for package in ("cublas", "cudnn")]
        existing = os.environ.get("PATH", "").split(os.pathsep)
        normalized = {os.path.normcase(item) for item in existing if item}
        added: list[str] = []
        for directory in directories:
            if not directory.is_dir():
                continue
            value = str(directory)
            if os.path.normcase(value) not in normalized:
                added.append(value)
                normalized.add(os.path.normcase(value))
            try:
                self._dll_directory_handles.append(os.add_dll_directory(value))
            except (AttributeError, OSError) as error:
                logger.warning("Could not add CUDA DLL search directory %s: %s", value, error)
        if added:
            os.environ["PATH"] = os.pathsep.join([*added, *existing])
        self._dll_search_prepared = True

    @staticmethod
    def _decode_audio_with_ffmpeg(path: Path):
        import numpy as np

        if not path.is_file():
            raise TranscriptionError(f"Audio or video file is missing: {path}")
        with tempfile.TemporaryDirectory(prefix="thepod-whisper-decode-") as temporary_directory:
            decoded_path = Path(temporary_directory) / "audio-16khz-mono.f32le"
            command = [tool_path("ffmpeg"), "-nostdin", "-v", "error", "-y", "-i", str(path), "-map", "0:a:0", "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_f32le", "-f", "f32le", str(decoded_path)]
            try:
                result = subprocess.run(command, capture_output=True, timeout=3600)
            except (OSError, subprocess.TimeoutExpired) as error:
                raise TranscriptionError(f"FFmpeg could not decode the media for local transcription: {error}") from error
            if result.returncode or not decoded_path.is_file():
                detail = result.stderr.decode("utf-8", errors="replace").strip()[-1000:]
                raise TranscriptionError(detail or "FFmpeg could not decode an audio track for local transcription.")
            audio = np.fromfile(decoded_path, dtype=np.float32)
            if audio.size == 0:
                raise TranscriptionError("FFmpeg decoded an empty audio track for local transcription.")
            return audio

    @property
    def configured(self) -> bool:
        try:
            self._prepare_windows_cuda_dlls()
            import faster_whisper  # noqa: F401
            return True
        except ImportError:
            return False

    def transcribe_file(self, path: Path, language: str | None = None, task: str | None = None) -> dict[str, Any]:
        language = language or TRANSCRIPTION_LANGUAGE or None
        selected_task = task if task in {"transcribe", "translate"} else self.task
        audio = self._decode_audio_with_ffmpeg(path)
        try:
            self._prepare_windows_cuda_dlls()
            from faster_whisper import WhisperModel
        except ImportError as error:
            raise TranscriptionError("Local transcription needs faster-whisper. Install it in the backend environment or set OPENAI_TRANSCRIPTION_PROVIDER=openai.") from error
        if self.device == "auto":
            try:
                import ctranslate2
                self.device = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
            except Exception as error:
                logger.warning("Could not detect a CUDA device; using CPU int8 transcription. Details: %s", error)
                self.device, self.compute_type = "cpu", "int8"
        if self._loaded_model is None:
            try:
                self._loaded_model = WhisperModel(self.model, device=self.device, compute_type=self.compute_type)
            except Exception as error:
                if self.device == "cpu":
                    raise TranscriptionError(f"Could not load the local speech model on CPU: {error}") from error
                logger.warning("GPU speech-model startup failed; retrying locally on CPU with int8. This transcription will be slower. Details: %s", error)
                self.device, self.compute_type = "cpu", "int8"
                try:
                    self._loaded_model = WhisperModel(self.model, device="cpu", compute_type="int8")
                except Exception as cpu_error:
                    raise TranscriptionError(f"Could not load the local speech model on GPU or CPU: {cpu_error}") from cpu_error
        try:
            segments, info = self._loaded_model.transcribe(audio, language=language, task=selected_task, word_timestamps=True, vad_filter=False)
            segment_values = list(segments)
        except Exception as error:
            if self.device == "cpu":
                raise TranscriptionError(f"Local transcription failed: {error}") from error
            logger.warning("GPU transcription failed; retrying locally on CPU with int8. This transcription will be slower. Details: %s", error)
            self.device, self.compute_type = "cpu", "int8"
            try:
                self._loaded_model = WhisperModel(self.model, device="cpu", compute_type="int8")
                segments, info = self._loaded_model.transcribe(audio, language=language, task=selected_task, word_timestamps=True, vad_filter=False)
                segment_values = list(segments)
            except Exception as cpu_error:
                raise TranscriptionError(f"Local transcription failed on GPU and CPU fallback: {cpu_error}") from cpu_error
        segment_rows, word_rows, text_rows = [], [], []
        for segment in segment_values:
            text_rows.append(segment.text.strip())
            segment_rows.append({"start": float(segment.start), "end": float(segment.end), "text": segment.text.strip()})
            for word in segment.words or []:
                word_rows.append({"start": float(word.start), "end": float(word.end), "word": word.word, "speaker_id": None})
        return {"text": " ".join(text_rows).strip(), "segments": segment_rows, "words": word_rows, "language": info.language}


def transcription_provider() -> OpenAITranscriptionProvider | FasterWhisperProvider:
    if os.getenv("OPENAI_TRANSCRIPTION_PROVIDER", "openai").strip().lower() in {"faster-whisper", "local", "faster_whisper"}:
        return FasterWhisperProvider()
    return OpenAITranscriptionProvider()

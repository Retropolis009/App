"""Provider interface and OpenAI file-transcription adapter."""

import json
import mimetypes
import os
import time
import uuid
from pathlib import Path
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from app.config import load_local_env

load_local_env()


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

    def transcribe_file(self, path: Path, language: str | None = None) -> dict[str, Any]:
        language = language or os.getenv("TRANSCRIPTION_LANGUAGE", "").strip() or None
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
                if self.model != "whisper-1" and not payload.get("segments") and not payload.get("words"):
                    raise TranscriptionError(f"Model '{self.model}' did not return timestamps required for editing. Use whisper-1 until its Feb 26, 2027 shutdown or set OPENAI_TRANSCRIPTION_PROVIDER=faster-whisper.")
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
        self.model = os.getenv("FASTER_WHISPER_MODEL", "small")
        self._loaded_model = None

    @property
    def configured(self) -> bool:
        try:
            import faster_whisper  # noqa: F401
            return True
        except ImportError:
            return False

    def transcribe_file(self, path: Path, language: str | None = None) -> dict[str, Any]:
        language = language or os.getenv("TRANSCRIPTION_LANGUAGE", "").strip() or None
        try:
            from faster_whisper import WhisperModel
        except ImportError as error:
            raise TranscriptionError("Local transcription needs faster-whisper. Install it in the backend environment or set OPENAI_TRANSCRIPTION_PROVIDER=openai.") from error
        if self._loaded_model is None:
            self._loaded_model = WhisperModel(self.model, device=os.getenv("FASTER_WHISPER_DEVICE", "cpu"), compute_type=os.getenv("FASTER_WHISPER_COMPUTE_TYPE", "int8"))
        segments, info = self._loaded_model.transcribe(str(path), language=language, word_timestamps=True, vad_filter=False)
        segment_rows, word_rows, text_rows = [], [], []
        for segment in segments:
            text_rows.append(segment.text.strip())
            segment_rows.append({"start": float(segment.start), "end": float(segment.end), "text": segment.text.strip()})
            for word in segment.words or []:
                word_rows.append({"start": float(word.start), "end": float(word.end), "word": word.word, "speaker_id": None})
        return {"text": " ".join(text_rows).strip(), "segments": segment_rows, "words": word_rows, "language": info.language}


def transcription_provider() -> OpenAITranscriptionProvider | FasterWhisperProvider:
    if os.getenv("OPENAI_TRANSCRIPTION_PROVIDER", "openai").strip().lower() in {"faster-whisper", "local", "faster_whisper"}:
        return FasterWhisperProvider()
    return OpenAITranscriptionProvider()

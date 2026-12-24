"""Provider interface and OpenAI Responses API adapter for frame analysis."""

import base64
import json
import os
import time
from pathlib import Path
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from app.config import load_local_env

load_local_env()


class VisualAnalysisProvider(Protocol):
    name: str
    model: str
    def analyze_frame(self, path: Path, timestamp_seconds: float) -> dict[str, Any]: ...


class VisualAnalysisError(RuntimeError):
    pass


class OpenAIVisualProvider:
    name = "openai"
    endpoint = "https://api.openai.com/v1/responses"

    def __init__(self, api_key: str | None = None, model: str | None = None, timeout: int = 180):
        self.api_key = api_key if api_key is not None else os.getenv("OPENAI_API_KEY", "")
        self.model = model or os.getenv("OPENAI_VISION_MODEL", "gpt-5.4-mini")
        self.detail = os.getenv("OPENAI_VISION_DETAIL", "low").strip().lower()
        if self.detail not in {"low", "high", "auto"}:
            self.detail = "low"
        self.timeout = timeout
        self.last_usage: dict[str, int] = {}

    @property
    def configured(self) -> bool:
        return bool(self.api_key.strip())

    def analyze_frame(self, path: Path, timestamp_seconds: float) -> dict[str, Any]:
        if not self.configured:
            raise VisualAnalysisError("Visual analysis is not configured. Set OPENAI_API_KEY in Windows environment variables or the project .env file, then restart the desktop app.")
        if not path.is_file():
            raise VisualAnalysisError(f"Selected frame is missing: {path.name}")
        encoded = base64.b64encode(path.read_bytes()).decode("ascii")
        body = json.dumps({
            "model": self.model,
            "input": [{"role": "user", "content": [
                {"type": "input_text", "text": (
                    f"Analyze this single video frame sampled at {timestamp_seconds:.3f} seconds. "
                    "Return only conservative, directly visible observations. Do not infer identity, intent, "
                    "or events outside the frame. For unreadable on-screen text return an empty list. "
                    "Describe subjects, objects, visible action, setting, framing, notable visual details, "
                    "and possible editing usefulness. Use a 0-1 confidence estimate for visual clarity."
                )},
                {"type": "input_image", "detail": self.detail, "image_url": f"data:image/jpeg;base64,{encoded}"},
            ]}],
            "text": {"format": {"type": "json_schema", "name": "frame_analysis", "strict": True, "schema": {
                "type": "object", "additionalProperties": False,
                "properties": {
                    "description": {"type": "string"},
                    "subjects": {"type": "array", "items": {"type": "string"}},
                    "objects": {"type": "array", "items": {"type": "string"}},
                    "actions": {"type": "array", "items": {"type": "string"}},
                    "framing": {"type": "string"},
                    "visual_events": {"type": "array", "items": {"type": "string"}},
                    "on_screen_text": {"type": "array", "items": {"type": "string"}},
                    "editing_moments": {"type": "array", "items": {"type": "string"}},
                    "confidence": {"type": "number"}
                },
                "required": ["description", "subjects", "objects", "actions", "framing", "visual_events", "on_screen_text", "editing_moments", "confidence"]
            }}}
        }).encode("utf-8")
        request = Request(self.endpoint, data=body, headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}, method="POST")
        for attempt in range(3):
            try:
                with urlopen(request, timeout=self.timeout) as response:
                    payload = json.loads(response.read().decode("utf-8"))
                usage = payload.get("usage", {})
                self.last_usage = {key: int(usage.get(key, 0) or 0) for key in ("input_tokens", "output_tokens", "total_tokens")}
                output = "\n".join(block.get("text", "") for item in payload.get("output", []) for block in item.get("content", []) if block.get("type") == "output_text")
                result = json.loads(output)
                if not isinstance(result, dict) or not isinstance(result.get("description"), str):
                    raise VisualAnalysisError("Vision API returned an unexpected structured response.")
                confidence = result.get("confidence")
                if not isinstance(confidence, (int, float)) or not 0 <= confidence <= 1:
                    result["confidence"] = None
                return result
            except HTTPError as error:
                detail = self._error_detail(error.read())
                if error.code in {429, 500, 502, 503, 504} and attempt < 2:
                    time.sleep(2 ** attempt)
                    continue
                if error.code == 401:
                    raise VisualAnalysisError("OpenAI rejected OPENAI_API_KEY. Check the key and restart the desktop app.") from error
                raise VisualAnalysisError(f"OpenAI visual analysis failed (HTTP {error.code}): {detail}") from error
            except (URLError, TimeoutError, OSError) as error:
                if attempt < 2:
                    time.sleep(2 ** attempt)
                    continue
                raise VisualAnalysisError(f"Could not reach the OpenAI vision API after 3 attempts: {error}") from error
            except (ValueError, KeyError, AttributeError) as error:
                raise VisualAnalysisError("OpenAI returned an invalid structured visual analysis response.") from error
        raise VisualAnalysisError("OpenAI visual analysis failed after retries.")

    @staticmethod
    def _error_detail(data: bytes) -> str:
        try:
            payload = json.loads(data.decode("utf-8"))
            return str(payload.get("error", {}).get("message") or payload.get("detail") or "No error detail was returned.")[:800]
        except (ValueError, AttributeError):
            return data.decode("utf-8", errors="replace")[:800] or "No error detail was returned."

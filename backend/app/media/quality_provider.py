"""Evidence-bounded post-production review using the configured OpenAI credential."""
import base64
import json
import os
import time
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from app.config import load_local_env

load_local_env()

from app.media.analysis import extract_frame


class OpenAIQualityReviewProvider:
    name = "openai"
    endpoint = "https://api.openai.com/v1/responses"

    def __init__(self, api_key: str | None = None, model: str | None = None, timeout: int = 180):
        self.api_key = api_key if api_key is not None else os.getenv("OPENAI_API_KEY", "")
        self.model = model or os.getenv("OPENAI_QUALITY_MODEL", os.getenv("OPENAI_EDITING_MODEL", "gpt-5.4-mini"))
        self.timeout = timeout

    @property
    def configured(self) -> bool: return bool(self.api_key.strip())

    def review(self, *, plan: dict[str, Any], analysis_references: list[dict[str, Any]], original_instructions: str, revision_instruction: str, report: dict[str, Any], execution: dict[str, Any]) -> dict[str, Any]:
        if not self.configured: raise RuntimeError("OpenAI quality review is not configured.")
        export = Path(report["output_path"])
        metadata = report.get("metadata") or {}
        samples = []
        duration = float(metadata.get("duration") or 0)
        if duration > 0:
            for fraction in (0.12, 0.38, 0.64, 0.9):
                timestamp = min(duration - 0.05, max(0, duration * fraction))
                frame = export.parent / f".qc-{report['id'][:8]}-{int(fraction*100)}.jpg"
                try:
                    extract_frame(export, frame, timestamp)
                    samples.append((timestamp, frame.read_bytes()))
                finally: frame.unlink(missing_ok=True)
        evidence = {
            "original_user_instructions": original_instructions,
            "revision_instruction": revision_instruction,
            "instructions": plan.get("plan_title"),
            "interpretation": plan.get("interpretation"),
            "segments": [{"segment_id": s.get("segment_id"), "purpose": s.get("purpose"), "source_asset_id": s.get("source_asset_id"), "source_in_seconds": s.get("source_in_seconds"), "source_out_seconds": s.get("source_out_seconds"), "timeline_start_seconds": s.get("timeline_start_seconds"), "timeline_end_seconds": s.get("timeline_end_seconds"), "captions_enabled": s.get("captions_enabled"), "titles_overlays": s.get("titles_overlays", []), "transcript_evidence": s.get("transcript_evidence", []), "visual_evidence": s.get("visual_evidence", [])} for s in plan.get("segments", [])],
            "transcript_and_visual_references": analysis_references,
            "export_metadata": metadata,
            "automated_findings": (report.get("report") or {}).get("issues", []),
            "execution_operations": [{"kind": op.get("kind"), "status": op.get("status"), "error": op.get("error"), "source_refs": op.get("source_refs")} for op in execution.get("operations", [])],
        }
        content: list[dict[str, Any]] = [{"type": "input_text", "text": "Review this export conservatively against the plan and evidence. Findings are subjective recommendations, never technical verification. Do not infer unseen frames or claim the full edit is represented by four samples. Return specific suggestions with evidence and timestamps where visible."}, {"type": "input_text", "text": json.dumps(evidence, ensure_ascii=False)[:50000]}]
        for timestamp, data in samples:
            content.append({"type": "input_text", "text": f"Selected export frame at {timestamp:.2f} seconds."})
            content.append({"type": "input_image", "detail": os.getenv("OPENAI_VISION_DETAIL", "low"), "image_url": "data:image/jpeg;base64," + base64.b64encode(data).decode("ascii")})
        nullable_number = {"anyOf":[{"type":"number"},{"type":"null"}]}
        nullable_string = {"anyOf":[{"type":"string"},{"type":"null"}]}
        schema = {"type":"object","additionalProperties":False,"properties":{"summary":{"type":"string"},"recommendations":{"type":"array","items":{"type":"object","additionalProperties":False,"properties":{"severity":{"type":"string","enum":["major","minor","informational"]},"category":{"type":"string"},"recommendation":{"type":"string"},"evidence":{"type":"string"},"timestamp_seconds":nullable_number,"segment_id":nullable_string},"required":["severity","category","recommendation","evidence","timestamp_seconds","segment_id"]}}},"required":["summary","recommendations"]}
        body = json.dumps({"model": self.model, "input": [{"role":"user","content":content}], "text":{"format":{"type":"json_schema","name":"quality_review","strict":True,"schema":schema}}}).encode()
        request = Request(self.endpoint, data=body, headers={"Authorization":f"Bearer {self.api_key}","Content-Type":"application/json"}, method="POST")
        for attempt in range(3):
            try:
                with urlopen(request, timeout=self.timeout) as response: payload = json.loads(response.read().decode())
                text = "\n".join(block.get("text", "") for item in payload.get("output", []) for block in item.get("content", []) if block.get("type") == "output_text")
                parsed = json.loads(text)
                if not isinstance(parsed.get("recommendations"), list): raise ValueError("Missing recommendations.")
                return parsed
            except HTTPError as error:
                detail = error.read().decode(errors="replace")[:500]
                if error.code in {429, 500, 502, 503, 504} and attempt < 2: time.sleep(2 ** attempt); continue
                raise RuntimeError(f"OpenAI quality review failed (HTTP {error.code}): {detail}") from error
            except (URLError, TimeoutError, OSError) as error:
                if attempt < 2: time.sleep(2 ** attempt); continue
                raise RuntimeError(f"OpenAI quality review connection failed: {error}") from error
            except (ValueError, KeyError, AttributeError) as error:
                raise RuntimeError("OpenAI returned an invalid quality review response.") from error
        raise RuntimeError("OpenAI quality review failed after retries.")

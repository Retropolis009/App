"""OpenAI provider adapter for creating versioned structured editing plans."""

import json
import os
import time
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from app.config import load_local_env

load_local_env()

from app.media.editing_plan_schema import EditingPlan


class EditingPlanProvider(Protocol):
    name: str
    model: str
    def generate(self, payload: dict[str, Any], correction_errors: list[str] | None = None) -> dict[str, Any]: ...


class EditingPlanError(RuntimeError):
    pass


class OpenAIEditingPlanProvider:
    name = "openai"
    endpoint = "https://api.openai.com/v1/responses"

    def __init__(self, api_key: str | None = None, model: str | None = None, timeout: int = 300):
        self.api_key = api_key if api_key is not None else os.getenv("OPENAI_API_KEY", "")
        self.model = model or os.getenv("OPENAI_EDITING_MODEL", "gpt-5.4-mini")
        self.timeout = timeout
        self.last_usage: dict[str, int] = {}
        self.total_usage = {"input_tokens": 0, "output_tokens": 0}

    @property
    def configured(self) -> bool:
        return bool(self.api_key.strip())

    def generate(self, payload: dict[str, Any], correction_errors: list[str] | None = None) -> dict[str, Any]:
        if not self.configured:
            raise EditingPlanError("Editing plan generation is not configured. Set OPENAI_API_KEY in Windows environment variables or the project .env file, then restart the desktop app.")
        instructions = (
            "You create editing plans for a human to review before any later execution. Return only a plan that follows the supplied schema. "
            "Use only supplied asset IDs, transcript reference IDs, visual scene reference IDs, speaker labels, and source timestamps. "
            "Never invent dialogue, quotations, speakers, scenes, assets, or timestamps. Do not emit code, commands, paths, or filesystem instructions. "
            "For an opening hook, prefer an actually supplied compelling transcript statement and cite its reference; never invent a quotation. "
            "Every segment must cite transcript and/or visual references when relevant; preserve needed context and avoid repetition. "
            "Return a clear decision list classifying each material operation as required, recommended, or optional, with a short rationale. "
            "For each B-roll placement, provide the referenced scene ID, source in/out points within that scene, and its timeline insertion range within the segment. "
            "The source media metadata provides duration bounds. Source in/out points are media seconds. Timeline segments must be ordered, contiguous, "
            "and within the inferred/requested target duration. Infer ordinary defaults for unspecified format or style fields and state those defaults "
            "in the interpretation. Required, recommended, and optional operations must be classified distinctly. B-roll references must use supplied visual scene IDs. "
            "Do not claim the plan has been executed."
        )
        request_payload = dict(payload)
        if correction_errors:
            request_payload["validation_correction_required"] = correction_errors
            request_payload["correction_instruction"] = "Correct every listed validation error using the supplied valid references and timestamps. Do not preserve invalid values."
        body = json.dumps({
            "model": self.model,
            "max_output_tokens": int(os.getenv("OPENAI_EDITING_MAX_OUTPUT_TOKENS", "20000")),
            "input": [
                {"role": "developer", "content": instructions},
                {"role": "user", "content": json.dumps(request_payload, ensure_ascii=False)},
            ],
            "text": {"format": {"type": "json_schema", "name": "editing_plan_v1", "strict": True, "schema": EditingPlan.model_json_schema()}},
        }).encode("utf-8")
        request = Request(self.endpoint, data=body, headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}, method="POST")
        for attempt in range(3):
            try:
                with urlopen(request, timeout=self.timeout) as response:
                    response_payload = json.loads(response.read().decode("utf-8"))
                usage = response_payload.get("usage", {})
                self.last_usage = {key: int(usage.get(key, 0) or 0) for key in ("input_tokens", "output_tokens", "total_tokens")}
                self.total_usage["input_tokens"] += self.last_usage["input_tokens"]
                self.total_usage["output_tokens"] += self.last_usage["output_tokens"]
                output = "\n".join(block.get("text", "") for item in response_payload.get("output", []) for block in item.get("content", []) if block.get("type") == "output_text")
                result = json.loads(output)
                if not isinstance(result, dict):
                    raise EditingPlanError("The editing provider returned a response that was not a structured plan.")
                return result
            except HTTPError as error:
                detail = self._error_detail(error.read())
                if error.code in {429, 500, 502, 503, 504} and attempt < 2:
                    time.sleep(2 ** attempt)
                    continue
                if error.code == 401:
                    raise EditingPlanError("OpenAI rejected OPENAI_API_KEY. Check the key and restart the desktop app.") from error
                if error.code == 429:
                    if any(token in detail.casefold() for token in ("insufficient_quota", "quota", "billing", "credit", "usage limit")):
                        raise EditingPlanError("OpenAI has no available API credits or the account usage limit has been reached. Next: add API credits or raise the usage limit in OpenAI billing, then retry Generate editing plan.") from error
                    raise EditingPlanError(f"OpenAI rate limit or quota error: {detail}") from error
                raise EditingPlanError(f"OpenAI editing plan request failed (HTTP {error.code}): {detail}") from error
            except (URLError, TimeoutError, OSError) as error:
                if attempt < 2:
                    time.sleep(2 ** attempt)
                    continue
                raise EditingPlanError(f"Could not reach the OpenAI editing API after 3 attempts: {error}") from error
            except (ValueError, KeyError, AttributeError) as error:
                raise EditingPlanError("OpenAI returned an invalid structured editing plan response.") from error
        raise EditingPlanError("OpenAI editing plan generation failed after retries.")

    @staticmethod
    def _error_detail(data: bytes) -> str:
        try:
            payload = json.loads(data.decode("utf-8"))
            return str(payload.get("error", {}).get("message") or payload.get("detail") or "No error detail was returned.")[:800]
        except (ValueError, AttributeError):
            return data.decode("utf-8", errors="replace")[:800] or "No error detail was returned."

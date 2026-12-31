import os
import json
import logging
import shutil
import threading
from pathlib import Path
from typing import Any

from app.media.analysis import detect_scenes, extract_audio, extract_keyframes
from app.media.probe import probe_media
from app.media.segmentation import segments_from_scenes
from app.media.thumbnails import generate_thumbnail
from app.media.transcription import OpenAITranscriptionProvider, transcription_provider
from app.media.transcription_pipeline import transcribe_audio_file
from app.media.visual_pipeline import analyze_scenes
from app.media.visual_provider import OpenAIVisualProvider
from app.media.editing_plan_pipeline import build_media_context, generate_valid_plan
from app.media.editing_plan_provider import OpenAIEditingPlanProvider
from app.media.speakers import diarize_multitrack, diarize_pyannote
from app.storage.database import Database
from app.config import FASTER_WHISPER_TASK, START_FRESH_ON_LAUNCH

VIDEO = {".mp4", ".mov", ".mxf", ".avi", ".m4v", ".mkv", ".webm", ".mpg", ".mpeg", ".wmv"}
AUDIO = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".wma", ".aiff"}
logger = logging.getLogger(__name__)


def _bounded_setting(name: str, default: int, maximum: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except ValueError:
        value = default
    return min(max(1, value), maximum)


class MediaService:
    def __init__(self, db: Database, storage: Path):
        self.db, self.storage = db, storage
        self.thumbnails, self.analysis_dir = storage / "thumbnails", storage / "analysis"
        self._lock = threading.Lock()
        self._running: set[str] = set()
        self.sync_dir = storage / "sync"
        self.usage_dir = storage / "usage"
        self._usage_lock = threading.Lock()
        self.diarization_dir = storage / "diarization"

    def record_api_usage(self, project_id: str, step: str, model: str, *, asset_id: str | None = None, input_tokens: int = 0, output_tokens: int = 0, minutes: float = 0.0) -> None:
        input_rate = float(os.getenv("OPENAI_INPUT_USD_PER_MILLION", "0.75"))
        output_rate = float(os.getenv("OPENAI_OUTPUT_USD_PER_MILLION", "4.5"))
        transcription_rate = float(os.getenv("OPENAI_TRANSCRIPTION_USD_PER_MINUTE", "0.006"))
        cost = minutes * transcription_rate if step == "2A" and model != "faster-whisper" else (input_tokens * input_rate + output_tokens * output_rate) / 1_000_000
        item = {"step": step, "model": model, "asset_id": asset_id, "input_tokens": input_tokens, "output_tokens": output_tokens, "minutes": round(minutes, 3), "estimated_usd": round(cost, 8)}
        path = self.usage_dir / f"{project_id}.json"
        self.usage_dir.mkdir(parents=True, exist_ok=True)
        with self._usage_lock:
            entries = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []
            entries.append(item)
            temporary = path.with_suffix(".tmp")
            temporary.write_text(json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8")
            temporary.replace(path)

    def usage_summary(self, project_id: str) -> dict[str, Any]:
        path = self.usage_dir / f"{project_id}.json"
        rows = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []
        by_step = {step: {"input_tokens": 0, "output_tokens": 0, "minutes": 0.0, "estimated_usd": 0.0} for step in ("2A", "2B", "3")}
        by_asset: dict[str, dict[str, Any]] = {}
        for row in rows:
            total = by_step.get(row["step"])
            if total is None: continue
            for key in total: total[key] += row.get(key, 0)
            asset_key = row.get("asset_id") or "project-level"
            asset_total = by_asset.setdefault(asset_key, {"input_tokens": 0, "output_tokens": 0, "minutes": 0.0, "estimated_usd": 0.0})
            for key in asset_total: asset_total[key] += row.get(key, 0)
        return {"steps": by_step, "by_asset": by_asset, "estimated_total_usd": round(sum(row["estimated_usd"] for row in rows), 6), "calls": len(rows)}

    def get_sync(self, project_id: str) -> dict[str, Any] | None:
        path = self.sync_dir / f"{project_id}.json"
        if not path.is_file():
            return None
        try:
            result = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            path.unlink(missing_ok=True)
            return None
        assets = {item["id"]: item for item in self.db.list_media(project_id)}
        master_id = result.get("master_asset_id")
        master = assets.get(master_id)
        if not master or not (master.get("metadata") or {}).get("has_audio"):
            path.unlink(missing_ok=True)
            return None
        original_clips = result.get("clips") if isinstance(result.get("clips"), list) else []
        clips = [clip for clip in original_clips if isinstance(clip, dict) and clip.get("asset_id") in assets]
        if len(clips) != len(original_clips):
            result["clips"] = clips
            stale_note = "Stale sync rows for media removed from this project were cleared. Run Analyze sync to refresh offsets."
            existing_warning = str(result.get("warning") or "").strip()
            if stale_note not in existing_warning:
                result["warning"] = f"{existing_warning} {stale_note}".strip()
            self.save_sync(project_id, result)
        return result

    def save_sync(self, project_id: str, result: dict[str, Any]) -> None:
        self.sync_dir.mkdir(parents=True, exist_ok=True)
        path = self.sync_dir / f"{project_id}.json"
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(path)

    def clear_generated_workspace_cache(self, protected_source_paths: list[str] | None = None) -> None:
        """Remove generated workspace caches while preserving projects/exports and source files."""
        root = self.storage.resolve()
        protected = [Path(path).resolve(strict=False) for path in (protected_source_paths or [])]
        for name in ("thumbnails", "analysis", "sync", "diarization", "usage"):
            target = self.storage / name
            if target.parent.resolve() != root:
                continue
            resolved_target = target.resolve(strict=False)
            if any(source == resolved_target or resolved_target in source.parents for source in protected):
                logger.warning("Preserved generated cache folder containing an imported source file: %s", target)
                continue
            if target.is_symlink():
                target.unlink(missing_ok=True)
            elif target.is_dir():
                shutil.rmtree(target)

    def import_paths(self, project_id: str, paths: list[str]) -> dict[str, Any]:
        if not self.db.get_project(project_id): raise ValueError("Project not found.")
        imported, errors = [], []
        for raw in paths:
            try:
                candidate = Path(raw).expanduser().resolve(strict=True)
                files = [p for p in candidate.rglob("*") if p.is_file() and p.suffix.lower() in VIDEO | AUDIO] if candidate.is_dir() else [candidate]
                for path in files:
                    if path.suffix.lower() not in VIDEO | AUDIO: continue
                    try:
                        metadata = probe_media(path)
                        kind = "video" if metadata["has_video"] else "audio" if metadata["has_audio"] else None
                        if not kind: raise ValueError("File has no audio or video stream.")
                        key = f"{path}:{path.stat().st_size}:{path.stat().st_mtime_ns}"
                        asset = self.db.get_asset_by_source_key(key)
                        if asset is None:
                            asset = self.db.create_asset(key, path, kind)
                            self.db.update_metadata(asset["id"], metadata)
                            asset = self.db.get_asset(asset["id"])
                            if kind == "video":
                                try:
                                    thumb = generate_thumbnail(path, self.thumbnails, asset["id"], metadata)
                                    self.db.update_thumbnail(asset["id"], str(thumb), "ready")
                                except Exception as e: self.db.update_thumbnail(asset["id"], None, "failed", str(e))
                        self.db.link_asset(project_id, asset["id"])
                        job, created = self.db.create_or_get_job(project_id, asset["id"])
                        results = self.db.get_analysis_results(asset["id"])
                        required = (["scene_detection", "keyframe_extraction", "video_segmentation"] if kind == "video" else []) + (["audio_extraction"] if metadata.get("has_audio") else [])
                        analyzed = bool(required) and all(results.get(name, {}).get("status") == "complete" for name in required)
                        if job["status"] == "queued" and analyzed:
                            self.db.update_job(job["id"], status="succeeded", progress=100, stage="Already analyzed")
                        elif job["status"] == "queued": self._schedule(job["id"])
                        imported.append(asset["id"])
                    except Exception as e: errors.append({"path": str(path), "error": str(e)})
            except Exception as e: errors.append({"path": raw, "error": str(e)})
        return {"imported": list(dict.fromkeys(imported)), "errors": errors}

    @staticmethod
    def transcription_configuration() -> dict[str, Any]:
        provider = transcription_provider()
        try:
            import importlib.util
            pyannote_installed = importlib.util.find_spec("pyannote.audio") is not None
        except (ImportError, ModuleNotFoundError, ValueError):
            pyannote_installed = False
        hf_token_configured = bool(os.getenv("HF_TOKEN", "").strip())
        word_timestamps = provider.name == "faster-whisper" or provider.model == "whisper-1"
        deprecated = provider.name == "openai" and provider.model in {"whisper-1", "gpt-4o-transcribe", "gpt-4o-mini-transcribe", "gpt-4o-transcribe-diarize"}
        return {"provider": provider.name, "model": provider.model, "task": FASTER_WHISPER_TASK if FASTER_WHISPER_TASK in {"translate", "transcribe"} else "transcribe", "configured": provider.configured, "word_timestamps": word_timestamps, "speaker_labels": provider.name == "openai" and provider.model == "gpt-4o-transcribe-diarize", "deprecated": deprecated, "warning": "Scheduled to shut down February 26, 2027; switch to faster-whisper for word timestamps." if deprecated else None, "configuration_help": None if provider.configured else ("Install faster-whisper in the backend environment to transcribe locally." if provider.name == "faster-whisper" else "Set OPENAI_API_KEY in Windows environment variables or the project .env file, then restart the desktop app."), "diarization": {"package_installed": pyannote_installed, "token_configured": hf_token_configured, "configured": pyannote_installed and hf_token_configured, "setup_note": None if pyannote_installed and hf_token_configured else "Speaker labels need optional pyannote.audio and an HF_TOKEN. Transcription still works; camera switching can use Wide shot."}}

    @staticmethod
    def visual_configuration() -> dict[str, Any]:
        provider = OpenAIVisualProvider()
        return {"provider": provider.name, "model": provider.model, "configured": provider.configured, "detail": provider.detail, "sample_every": _bounded_setting("VISUAL_FRAME_SAMPLE_EVERY", 1, 1000), "max_frames": _bounded_setting("VISUAL_MAX_FRAMES", 80, 500), "configuration_help": None if provider.configured else "Set OPENAI_API_KEY in Windows environment variables or the project .env file, then restart the desktop app."}

    @staticmethod
    def editing_plan_configuration() -> dict[str, Any]:
        provider = OpenAIEditingPlanProvider()
        return {"provider": provider.name, "model": provider.model, "configured": provider.configured, "configuration_help": None if provider.configured else "Set OPENAI_API_KEY in Windows environment variables or the project .env file, then restart the desktop app."}

    def create_editing_request(self, project_id: str, natural_language: str, asset_ids: list[str] | None = None) -> dict[str, Any]:
        if not self.db.get_project(project_id):
            raise ValueError("Project not found.")
        natural_language = natural_language.strip()
        if not natural_language:
            raise ValueError("Enter editing instructions before generating a plan.")
        selected_ids = list(dict.fromkeys(asset_ids or []))
        # Retrieve now to reject missing footage or absent analysis before creating a job.
        build_media_context(self.db, project_id, selected_ids, natural_language)
        assets = self.db.list_media(project_id)
        source_ids = selected_ids or [asset["id"] for asset in assets]
        if not source_ids:
            raise ValueError("Import and analyze at least one media file before requesting an editing plan.")
        request = self.db.create_editing_request(project_id, natural_language, source_ids)
        return self._queue_editing_revision(request, "")

    def revise_editing_request(self, project_id: str, request_id: str, instruction: str) -> dict[str, Any]:
        request = self.db.get_editing_request(request_id)
        if not request or request["project_id"] != project_id:
            raise ValueError("Editing request was not found in this project.")
        if not instruction.strip():
            raise ValueError("Enter what you want changed in the next plan revision.")
        previous = request["revisions"][-1] if request["revisions"] else None
        if previous and previous["status"] in {"queued", "processing"}:
            raise ValueError("Wait for the current plan revision to finish before requesting another revision.")
        build_media_context(self.db, project_id, request["source_asset_ids"], request["natural_language"], instruction)
        return self._queue_editing_revision(request, instruction.strip())

    def _queue_editing_revision(self, request: dict[str, Any], instruction: str) -> dict[str, Any]:
        revision = self.db.create_editing_plan_revision(request["id"], instruction)
        anchor_asset_id = request["source_asset_ids"][0]
        job = self.db.create_job(request["project_id"], anchor_asset_id, "editing_plan")
        self.db.set_editing_plan_job(revision["id"], job["id"])
        self._schedule(job["id"])
        return {"request": self.db.get_editing_request(request["id"]), "revision": self.db.get_editing_plan_revision(revision["id"]), "job": self.db.get_job(job["id"])}

    def approve_editing_plan(self, project_id: str, request_id: str, revision_id: str) -> dict[str, Any]:
        request = self.db.get_editing_request(request_id)
        if not request or request["project_id"] != project_id:
            raise ValueError("Editing request was not found in this project.")
        revision = self.db.get_editing_plan_revision(revision_id)
        if not revision or revision["request_id"] != request_id:
            raise ValueError("Plan revision was not found.")
        if not self.db.approve_editing_plan_revision(revision_id):
            raise ValueError("Only a successfully validated plan can be approved.")
        return self.db.get_editing_plan_revision(revision_id)  # type: ignore[return-value]

    def start_visual_analysis(self, project_id: str, asset_id: str) -> dict[str, Any]:
        if not self.db.get_project(project_id) or not self.db.project_has_asset(project_id, asset_id):
            raise ValueError("Media asset was not found in this project.")
        asset = self.db.get_asset(asset_id)
        if not asset or asset["media_kind"] != "video":
            raise ValueError("Visual analysis requires a video media asset.")
        media_results = self.db.get_analysis_results(asset_id)
        if not media_results.get("scene_detection", {}).get("result") or not media_results.get("keyframe_extraction", {}).get("result"):
            raise ValueError("Wait for local scene detection and keyframe extraction to finish before starting visual analysis.")
        existing = self.db.get_visual_analysis(project_id, asset_id)
        job, _ = self.db.create_or_get_job(project_id, asset_id, "visual_analysis")
        if existing and existing["status"] == "completed":
            return {"analysis": existing, "job": job, "already_completed": True}
        if job["status"] == "queued":
            provider = OpenAIVisualProvider()
            self.db.save_visual_analysis(project_id, asset_id, provider=provider.name, model=provider.model, status="queued")
            self._schedule(job["id"])
        return {"analysis": self.db.get_visual_analysis(project_id, asset_id), "job": self.db.get_job(job["id"]), "already_completed": False}

    def start_transcription(self, project_id: str, asset_id: str, mode: str = "single_track", task: str = FASTER_WHISPER_TASK) -> dict[str, Any]:
        if not self.db.get_project(project_id) or not self.db.project_has_asset(project_id, asset_id):
            raise ValueError("Media asset was not found in this project.")
        asset = self.db.get_asset(asset_id)
        if not asset or not (asset["metadata"] or {}).get("has_audio"):
            raise ValueError("This media asset does not contain an audio stream to transcribe.")
        if mode not in {"multi_track", "single_track"}:
            raise ValueError("Diarization mode must be multi_track or single_track.")
        if task not in {"transcribe", "translate"}:
            task = "transcribe"
        self.diarization_dir.mkdir(parents=True, exist_ok=True)
        provider = transcription_provider()
        if provider.name != "faster-whisper":
            task = "transcribe"
        (self.diarization_dir / f"{project_id}-{asset_id}.json").write_text(json.dumps({"mode": mode, "task": task}), encoding="utf-8")
        existing = self.db.get_transcript(project_id, asset_id)
        if existing and existing["status"] == "completed":
            job = self.db.create_job(project_id, asset_id, "transcription")
        else:
            job, _ = self.db.create_or_get_job(project_id, asset_id, "transcription")
        if job["status"] == "queued":
            self.db.set_transcript_state(project_id, asset_id, provider.name, provider.model, "queued")
            self._schedule(job["id"])
        return {"transcript": self.db.get_transcript(project_id, asset_id), "job": self.db.get_job(job["id"]), "already_completed": False}

    def _schedule(self, job_id: str) -> None:
        with self._lock:
            if job_id in self._running: return
            self._running.add(job_id)
        threading.Thread(target=self._process, args=(job_id,), daemon=True).start()

    def _process(self, job_id: str) -> None:
        try:
            job = self.db.get_job(job_id)
            if not job: return
            if job["kind"] == "transcription":
                self._process_transcription(job)
                return
            if job["kind"] == "visual_analysis":
                self._process_visual_analysis(job)
                return
            if job["kind"] == "editing_plan":
                self._process_editing_plan(job)
                return
            asset = self.db.get_asset(job["asset_id"])
            path = Path(asset["original_path"])
            self.db.update_job(job_id, status="running", progress=0, progress_known=False, stage="Checking source", increment_attempt=True)
            if not path.is_file(): raise RuntimeError("Original media file is missing or unavailable.")
            metadata = asset["metadata"] or probe_media(path)
            duration = metadata.get("duration")
            results = self.db.get_analysis_results(asset["id"])
            progress = lambda name: lambda value: self.db.update_job(job_id, progress=value, progress_known=True, stage=name)
            if asset["media_kind"] == "video":
                if results.get("scene_detection", {}).get("status") != "complete":
                    self.db.update_job(job_id, progress=0, progress_known=bool(duration), stage="Scene detection")
                    scenes = detect_scenes(path, duration=duration, on_progress=progress("Scene detection"))
                    self.db.save_analysis_result(asset["id"], "scene_detection", "complete", scenes)
                    self.db.update_job(job_id, progress=100, progress_known=True, stage="Scene detection", completed_stage="Scene detection")
                else:
                    scenes = results["scene_detection"]["result"]
                    self.db.update_job(job_id, progress=100, progress_known=True, stage="Scene detection", completed_stage="Scene detection")
                if results.get("keyframe_extraction", {}).get("status") != "complete":
                    self.db.update_job(job_id, progress=0, progress_known=bool(duration), stage="Keyframe extraction")
                    keyframes = extract_keyframes(path, self.analysis_dir / asset["id"] / "keyframes", duration=duration, on_progress=progress("Keyframe extraction"))
                    keyframe_result = {"paths": keyframes, "threshold": 0.35}
                    self.db.save_analysis_result(asset["id"], "keyframe_extraction", "complete", keyframe_result)
                self.db.update_job(job_id, progress=100, progress_known=True, stage="Keyframe extraction", completed_stage="Keyframe extraction")
                if results.get("video_segmentation", {}).get("status") != "complete":
                    segments = segments_from_scenes(duration, scenes)
                    self.db.save_analysis_result(asset["id"], "video_segmentation", "complete", {"segments": segments, "source": "scene_detection"})
                self.db.update_job(job_id, progress=100, progress_known=True, stage="Video segmentation", completed_stage="Video segmentation")
            if metadata.get("has_audio"):
                audio_path = self.analysis_dir / asset["id"] / "audio.wav"
                if results.get("audio_extraction", {}).get("status") != "complete" or not audio_path.exists():
                    self.db.update_job(job_id, progress=0, progress_known=bool(duration), stage="Audio extraction")
                    extract_audio(path, audio_path, duration=duration, on_progress=progress("Audio extraction"))
                    self.db.save_analysis_result(asset["id"], "audio_extraction", "complete", {"path": str(audio_path), "format": "wav", "sample_rate": 16000, "channels": 2})
                self.db.update_job(job_id, progress=100, progress_known=True, stage="Audio extraction", completed_stage="Audio extraction")
            self.db.update_analysis_status(asset["id"], "complete")
            self.db.update_job(job_id, status="succeeded", progress=100, progress_known=True, stage="Complete", error="")
        except Exception as e:
            if 'job' in locals() and job and job.get("kind") == "transcription":
                transcript = self.db.get_transcript(job["project_id"], job["asset_id"])
                provider = transcription_provider()
                self.db.save_transcript(job["project_id"], job["asset_id"], provider=transcript["provider"] if transcript else provider.name, model=transcript["model"] if transcript else provider.model, status="failed", text=transcript["text"] if transcript else "", segments=transcript["segments"] if transcript else [], words=transcript["words"] if transcript else [], speakers=transcript["speakers"] if transcript else [], language=transcript["language"] if transcript else None, audio_analysis=transcript["audio_analysis"] if transcript else {}, error=str(e))
            elif 'job' in locals() and job and job.get("kind") == "visual_analysis":
                analysis = self.db.get_visual_analysis(job["project_id"], job["asset_id"])
                provider = OpenAIVisualProvider()
                self.db.save_visual_analysis(job["project_id"], job["asset_id"], provider=analysis["provider"] if analysis else provider.name, model=analysis["model"] if analysis else provider.model, status="failed", scenes=analysis["scenes"] if analysis else [], error=str(e))
            elif 'job' in locals() and job and job.get("kind") == "editing_plan":
                revision = self.db.get_editing_plan_revision_by_job(job_id)
                if revision:
                    self.db.save_editing_plan_revision(revision["id"], status="failed", error=str(e))
            elif 'asset' in locals():
                self.db.update_analysis_status(asset["id"], "failed", str(e))
                self.db.save_analysis_result(asset["id"], "media_analysis", "failed", error=str(e))
            self.db.update_job(job_id, status="failed", stage="Failed", error=str(e))
        finally:
            with self._lock: self._running.discard(job_id)

    def _process_transcription(self, job: dict[str, Any]) -> None:
        project_id, asset_id, job_id = job["project_id"], job["asset_id"], job["id"]
        asset = self.db.get_asset(asset_id)
        if not asset:
            raise RuntimeError("Transcription media asset no longer exists.")
        provider = transcription_provider()
        self.db.set_transcript_state(project_id, asset_id, provider.name, provider.model, "processing")
        self.db.update_job(job_id, status="running", progress=0, progress_known=False, stage="Checking transcription configuration", increment_attempt=True)
        if not provider.configured:
            if provider.name == "faster-whisper":
                raise RuntimeError("Local transcription needs faster-whisper installed in the backend Python environment.")
            raise RuntimeError("OpenAI transcription is not configured. Set OPENAI_API_KEY in Windows environment variables or the project .env file, then restart the desktop app.")
        source = Path(asset["original_path"])
        if not source.is_file():
            raise RuntimeError("Original media file is missing or unavailable.")
        metadata = asset["metadata"] or probe_media(source)
        audio_path = self.analysis_dir / asset_id / "audio.wav"
        self.db.update_job(job_id, stage="Preparing extracted audio", progress=0, progress_known=False)
        if not audio_path.is_file():
            extract_audio(source, audio_path, duration=metadata.get("duration"), on_progress=lambda pct: self.db.update_job(job_id, stage="Preparing extracted audio", progress=pct, progress_known=True))
        self.db.update_job(job_id, progress=100, progress_known=True, stage="Audio ready", completed_stage="Audio extraction")

        def update_stage(name: str, percent: int | None, known: bool) -> None:
            self.db.update_job(job_id, stage=name, progress=percent or 0, progress_known=known)

        start_offset = metadata.get("audio_start_seconds")
        if start_offset is None:
            start_offset = metadata.get("timeline_start_seconds") or 0.0
        sync = self.get_sync(project_id) or {}
        asset_sync = next((item for item in sync.get("clips", []) if item.get("asset_id") == asset_id), None)
        master_shift = float(asset_sync.get("offset_seconds") or 0.0) if asset_sync and not asset_sync.get("manual_review_required") else 0.0
        language = os.getenv("TRANSCRIPTION_LANGUAGE", "").strip() or None
        mode_path = self.diarization_dir / f"{project_id}-{asset_id}.json"
        mode_settings = json.loads(mode_path.read_text(encoding="utf-8")) if mode_path.is_file() else {}
        mode = mode_settings.get("mode", "single_track")
        task = mode_settings.get("task", FASTER_WHISPER_TASK if FASTER_WHISPER_TASK in {"translate", "transcribe"} else "transcribe")
        result = transcribe_audio_file(audio_path, self.analysis_dir / asset_id / "transcription-chunks", provider, source_offset=float(start_offset) + master_shift, language=language, task=task, stage=update_stage)
        diarization_warning = None
        if mode == "single_track":
            diarization_rows = result["words"] or result["segments"]
            for word in diarization_rows:
                word["start_seconds"] -= float(start_offset) + master_shift
                word["end_seconds"] -= float(start_offset) + master_shift
            try:
                diarize_pyannote(diarization_rows, audio_path)
            except (RuntimeError, ImportError, OSError, ValueError) as error:
                diarization_warning = "Speaker labels are unavailable. Install pyannote.audio, set HF_TOKEN, and accept the model terms; transcription is still ready and camera switching can use Wide shot."
                for word in diarization_rows:
                    word["speaker_id"] = None
                logger.warning("Single-file speaker diarization skipped: %s", error)
            finally:
                for word in diarization_rows:
                    word["start_seconds"] += float(start_offset) + master_shift
                    word["end_seconds"] += float(start_offset) + master_shift
        else:
            tracks = []
            for candidate in self.db.list_media(project_id):
                if candidate["media_kind"] == "audio" and candidate["id"] != asset_id:
                    path = Path(candidate["original_path"])
                    if not path.is_file():
                        continue
                    offset = next((float(row.get("offset_seconds") or 0) for row in sync.get("clips", []) if row.get("asset_id") == candidate["id"] and not row.get("manual_review_required")), 0.0)
                    tracks.append({"path": str(path), "offset_seconds": offset, "speaker_id": f"SPEAKER_{len(tracks):02d}"})
            diarize_multitrack(result["words"], tracks)
        # Project word labels to transcript segments by overlap majority.
        for segment in result["segments"]:
            counts: dict[str, float] = {}
            for word in result["words"]:
                overlap = max(0.0, min(segment["end_seconds"], word["end_seconds"]) - max(segment["start_seconds"], word["start_seconds"]))
                if overlap and word.get("speaker_id"):
                    counts[word["speaker_id"]] = counts.get(word["speaker_id"], 0.0) + overlap
            segment["speaker_id"] = max(counts, key=counts.get) if counts else None
        result["diarization_mode"] = mode
        result["audio_analysis"]["diarization_mode"] = mode
        result["audio_analysis"]["transcription_task"] = task
        if diarization_warning:
            result["audio_analysis"]["diarization_warning"] = diarization_warning
        result["timeline_clock"] = "project_master"
        self.record_api_usage(project_id, "2A", provider.name if provider.name == "faster-whisper" else provider.model, asset_id=asset_id, minutes=float(result.get("duration_seconds") or 0) / 60.0)
        speakers = sorted({str(value) for item in result["segments"] + result["words"] if (value := item.get("speaker_id")) is not None})
        self.db.save_transcript(project_id, asset_id, provider=result["provider"], model=result["model"], status="completed", text=result["text"], segments=result["segments"], words=result["words"], speakers=speakers, language=result["language"], audio_analysis=result["audio_analysis"])
        self.db.update_job(job_id, status="succeeded", progress=100, progress_known=True, stage="Transcript complete", error="", completed_stage="Transcription")

    def _process_visual_analysis(self, job: dict[str, Any]) -> None:
        project_id, asset_id, job_id = job["project_id"], job["asset_id"], job["id"]
        provider = OpenAIVisualProvider()
        self.db.update_job(job_id, status="running", progress=0, progress_known=False, stage="Checking visual analysis configuration", increment_attempt=True)
        if not provider.configured:
            raise RuntimeError("Visual analysis is not configured. Set OPENAI_API_KEY in Windows environment variables or the project .env file, then restart the desktop app.")
        asset = self.db.get_asset(asset_id)
        results = self.db.get_analysis_results(asset_id)
        scene_result = results.get("scene_detection", {}).get("result")
        keyframe_result = results.get("keyframe_extraction", {}).get("result")
        if not scene_result or not keyframe_result:
            raise RuntimeError("Local scene detection and keyframe extraction must finish before visual analysis can start.")
        transcript = self.db.get_transcript(project_id, asset_id)
        config = self.visual_configuration()
        previous = self.db.get_visual_analysis(project_id, asset_id)
        cached_scenes = previous["scenes"] if previous and previous["model"] == provider.model else []
        self.db.save_visual_analysis(project_id, asset_id, provider=provider.name, model=provider.model, status="processing", scenes=cached_scenes)

        def progress(index: int, total: int, scenes: list[dict[str, Any]]) -> None:
            percent = min(99, int(index * 100 / max(1, total)))
            self.db.update_job(job_id, progress=percent, progress_known=True, stage=f"Analyzed frame {index}/{total}")
            self.db.save_visual_analysis(project_id, asset_id, provider=provider.name, model=provider.model, status="processing", scenes=scenes)

        scenes = analyze_scenes(
            asset=asset, scene_detection=scene_result, keyframes=keyframe_result.get("paths", []), provider=provider,
            sample_every=config["sample_every"], max_frames=config["max_frames"], transcript=transcript, progress=progress,
            cached_scenes=cached_scenes,
            on_api_call=lambda: self.record_api_usage(project_id, "2B", provider.model, asset_id=asset_id, input_tokens=getattr(provider, "last_usage", {}).get("input_tokens", 0), output_tokens=getattr(provider, "last_usage", {}).get("output_tokens", 0)),
        )
        self.db.save_visual_analysis(project_id, asset_id, provider=provider.name, model=provider.model, status="completed", scenes=scenes)
        self.db.update_job(job_id, status="succeeded", progress=100, progress_known=True, stage="Visual analysis complete", error="", completed_stage="Visual analysis")

    def _process_editing_plan(self, job: dict[str, Any]) -> None:
        job_id = job["id"]
        revision = self.db.get_editing_plan_revision_by_job(job_id)
        if not revision:
            raise RuntimeError("Editing plan revision was not found for this processing job.")
        request = self.db.get_editing_request(revision["request_id"])
        if not request:
            raise RuntimeError("The editing request was removed before plan generation.")
        provider = OpenAIEditingPlanProvider()
        self.db.update_job(job_id, status="running", progress=0, progress_known=False, stage="Checking editing AI configuration", increment_attempt=True)
        self.db.save_editing_plan_revision(revision["id"], status="processing")
        if not provider.configured:
            raise RuntimeError("Editing plan generation is not configured. Set OPENAI_API_KEY in Windows environment variables or the project .env file, then restart the desktop app.")

        def progress(stage: str, percent: int, known: bool) -> None:
            self.db.update_job(job_id, stage=stage, progress=0, progress_known=False)

        before_usage = dict(provider.total_usage)
        plan, validation = generate_valid_plan(self.db, request["project_id"], request, revision, provider, progress)
        delta_usage = {key: provider.total_usage[key] - before_usage.get(key, 0) for key in provider.total_usage}
        self.record_api_usage(request["project_id"], "3", provider.model, input_tokens=delta_usage["input_tokens"], output_tokens=delta_usage["output_tokens"])
        if validation["valid"] and plan is not None:
            self.db.save_editing_plan_revision(revision["id"], status="completed", plan=plan, validation=validation)
            self.db.update_job(job_id, status="succeeded", progress=100, progress_known=True, stage="Plan validated", error="", completed_stage="Plan validation")
        else:
            error = "Plan failed validation after one correction attempt: " + "; ".join(validation["errors"])
            self.db.save_editing_plan_revision(revision["id"], status="invalid", plan=plan, validation=validation, error=error)
            self.db.update_job(job_id, status="failed", progress=100, progress_known=True, stage="Plan rejected by validation", error=error)

    def retry(self, job_id: str) -> bool:
        job = self.db.retry_job(job_id)
        if not job: return False
        if job["kind"] == "transcription":
            provider = transcription_provider()
            self.db.set_transcript_state(job["project_id"], job["asset_id"], provider.name, provider.model, "queued")
        elif job["kind"] == "visual_analysis":
            provider = OpenAIVisualProvider()
            existing = self.db.get_visual_analysis(job["project_id"], job["asset_id"])
            cached_scenes = existing["scenes"] if existing and existing["model"] == provider.model else []
            self.db.save_visual_analysis(job["project_id"], job["asset_id"], provider=provider.name, model=provider.model, status="queued", scenes=cached_scenes)
        elif job["kind"] == "editing_plan":
            revision = self.db.get_editing_plan_revision_by_job(job_id)
            if revision:
                self.db.save_editing_plan_revision(revision["id"], status="queued", error=None)
        self._schedule(job_id)
        return True


data_dir = Path(os.getenv("VIDEO_APP_DATA_DIR", str(Path.home() / ".ai-video-automation")))
database = Database(data_dir)
database.initialize()
media_service = MediaService(database, data_dir)
if START_FRESH_ON_LAUNCH:
    protected_sources = database.reset_workspace()
    media_service.clear_generated_workspace_cache(protected_sources)
database.ensure_default_project()
for _job_id in database.recover_interrupted_jobs(): media_service._schedule(_job_id)

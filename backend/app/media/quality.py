"""Post-export technical verification and evidence-backed local QC."""
import hashlib
import json
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.media.analysis import run_ffmpeg, extract_frame
from app.media.probe import probe_media
from app.media.quality_provider import OpenAIQualityReviewProvider
from app.media.service import database, media_service


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _threshold(name: str, default: float, minimum: float, maximum: float) -> float:
    try: value = float(os.getenv(name, str(default)))
    except ValueError: value = default
    return min(maximum, max(minimum, value))


class QualityService:
    def __init__(self) -> None:
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="export-qc")
        self.lock = threading.Lock()
        self.running: set[str] = set()

    def start_for_job(self, job_id: str) -> dict[str, Any]:
        job = database.get_execution_job(job_id)
        if not job or job["status"] != "completed":
            raise ValueError("A completed Premiere execution is required for export verification.")
        export = next((op.get("result") for op in job["operations"] if op["kind"] == "export" and op["status"] == "succeeded"), None)
        if not export or not export.get("confirmed") or not export.get("output_path"):
            raise ValueError("The execution history has no Premiere-confirmed export file.")
        with database.connect() as db:
            row = db.execute("SELECT * FROM quality_reports WHERE execution_job_id=?", (job_id,)).fetchone()
            if not row:
                report_id = str(uuid4()); now = _now()
                db.execute("INSERT INTO quality_reports(id,execution_job_id,revision_id,output_path,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?)", (report_id, job_id, job["revision_id"], export["output_path"], "queued", now, now))
                row = db.execute("SELECT * FROM quality_reports WHERE id=?", (report_id,)).fetchone()
        report = self._decode(row)
        if report["status"] in {"queued", "verifying"}:
            with self.lock:
                if report["id"] not in self.running:
                    self.running.add(report["id"])
                    self.pool.submit(self._verify, report["id"])
        return report

    @staticmethod
    def _decode(row: Any) -> dict[str, Any]:
        item = dict(row)
        for key in ("metadata_json", "report_json"):
            item[key.removesuffix("_json")] = json.loads(item.pop(key)) if item.get(key) else None
        item["verified"] = bool(item["verified"])
        return item

    def get(self, report_id: str) -> dict[str, Any] | None:
        with database.connect() as db: row = db.execute("SELECT * FROM quality_reports WHERE id=?", (report_id,)).fetchone()
        if not row: return None
        report = self._decode(row)
        if report["status"] in {"queued", "verifying"}:
            with self.lock:
                if report_id not in self.running:
                    self.running.add(report_id); self.pool.submit(self._verify, report_id)
        return report

    def _verify(self, report_id: str) -> None:
        try:
            with database.connect() as db:
                row = db.execute("SELECT * FROM quality_reports WHERE id=?", (report_id,)).fetchone()
                if not row: return
                db.execute("UPDATE quality_reports SET status='verifying',updated_at=? WHERE id=?", (_now(), report_id))
            report = self._decode(row)
            path = Path(report["output_path"])
            checks: list[dict[str, Any]] = []
            def check(name: str, category: str, ok: bool, message: str, severity: str = "major", timestamp: float | None = None, reference: str | None = None) -> None:
                checks.append({"name": name, "category": category, "status": "passed" if ok else "failed", "severity": severity, "message": message, "timestamp_seconds": timestamp, "reference": reference})

            if not path.is_file() or path.stat().st_size <= 0:
                check("file_access", "integrity", False, "Export is missing, inaccessible, or empty.", "critical")
                raise RuntimeError("Export is missing, inaccessible, or empty.")
            initial_stat = path.stat()
            metadata = probe_media(path)
            check("ffprobe_readable", "integrity", bool(metadata.get("has_video")), "FFprobe read the exported file and found a video stream." if metadata.get("has_video") else "Export contains no video stream.", "critical")
            if not metadata.get("has_video"): raise RuntimeError("Export contains no video stream.")
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""): digest.update(chunk)
            check("file_hash", "integrity", True, f"SHA-256 recorded for {path.stat().st_size} bytes.", "informational")
            revision = database.get_editing_plan_revision(report["revision_id"])
            plan = (revision or {}).get("plan") or {}
            settings = plan.get("export_settings", {})
            validation = (revision or {}).get("validation") or {}
            plan_approved = (revision or {}).get("approval_status") == "approved"
            check("approved_revision", "timeline", plan_approved, "Export is associated with an approved plan revision." if plan_approved else "The associated plan revision was not approved.", "critical")
            expected_duration = validation.get("requested_duration_seconds") or plan.get("interpretation", {}).get("target_duration_seconds")
            actual_duration = metadata.get("duration") or 0
            tolerance = max(1.0, float(validation.get("duration_tolerance_seconds", 2.0)))
            if expected_duration:
                delta = abs(actual_duration - float(expected_duration))
                check("duration", "metadata", delta <= tolerance, f"Export duration {actual_duration:.2f}s; expected {float(expected_duration):.2f}s ± {tolerance:.2f}s." if delta > tolerance else f"Export duration {actual_duration:.2f}s is within {tolerance:.2f}s of the plan target.", "critical" if delta > max(5, tolerance * 2) else "major")
            width, height = metadata.get("width"), metadata.get("height")
            if settings.get("resolution_width") and settings.get("resolution_height"):
                ok = width == settings["resolution_width"] and height == settings["resolution_height"]
                check("resolution", "metadata", ok, f"Export is {width}×{height}; plan requests {settings['resolution_width']}×{settings['resolution_height']}.", "major")
            actual_fps = metadata.get("frame_rate")
            expected_fps = settings.get("frame_rate")
            if expected_fps:
                fps_tolerance = max(0.05, float(expected_fps) * 0.001)
                ok = actual_fps is not None and abs(float(actual_fps) - float(expected_fps)) <= fps_tolerance
                check("frame_rate", "metadata", ok, f"Export frame rate is {actual_fps}; plan requests {expected_fps} fps.", "major")
            def codec_id(value: Any) -> str:
                compact = re.sub(r"[^a-z0-9]", "", str(value or "").lower())
                if "h264" in compact or "avc" in compact: return "h264"
                if "h265" in compact or "hevc" in compact: return "hevc"
                if "mpeg4" in compact or "mp4v" in compact or "xvid" in compact: return "mpeg4"
                return compact
            for name, expected, actual in (("video_codec", settings.get("video_codec"), metadata.get("video_codec")), ("audio_codec", settings.get("audio_codec"), metadata.get("audio_codec")), ("container", settings.get("container"), metadata.get("format"))):
                if expected:
                    ok = (codec_id(expected) == codec_id(actual)) if name.endswith("codec") else str(expected).lower() in str(actual or "").lower()
                    check(name, "metadata", ok, f"Detected {actual}; plan requests {expected}.", "major")
            if width and height and settings.get("aspect_ratio"):
                actual_ratio = width / height
                expected_ratio = str(settings["aspect_ratio"])
                try: expected_value = float(expected_ratio.split(":")[0]) / float(expected_ratio.split(":")[1])
                except (ValueError, ZeroDivisionError, IndexError): expected_value = None
                if expected_value:
                    ok = abs(actual_ratio - expected_value) < 0.02
                    check("aspect_ratio", "metadata", ok, f"Detected aspect ratio {actual_ratio:.3f}; plan requests {expected_ratio}.", "major")
            source_ids = set(plan.get("source_asset_ids", [])) | {segment.get("source_asset_id") for segment in plan.get("segments", []) if segment.get("source_asset_id")}
            expected_audio = any(((database.get_asset(asset_id) or {}).get("metadata") or {}).get("has_audio") for asset_id in source_ids)
            if plan.get("global_audio_instructions") or any(segment.get("audio_instructions") for segment in plan.get("segments", [])): expected_audio = True
            if expected_audio: check("audio_stream", "audio", bool(metadata.get("has_audio")), "Audio stream is present." if metadata.get("has_audio") else "The plan uses source audio or audio instructions, but the export has no audio stream.", "critical")
            video_stream = next((stream for stream in metadata.get("streams", []) if stream.get("type") == "video"), None)
            audio_stream = next((stream for stream in metadata.get("streams", []) if stream.get("type") == "audio"), None)
            if video_stream and audio_stream and video_stream.get("duration") is not None and audio_stream.get("duration") is not None:
                av_delta = abs(float(video_stream["duration"]) - float(audio_stream["duration"]))
                av_tolerance = _threshold("QC_AV_DURATION_TOLERANCE_SECONDS", 0.5, 0.05, 10)
                check("audio_video_duration", "audio", av_delta <= av_tolerance, f"Audio and video stream duration difference is {av_delta:.2f}s (allowed {av_tolerance:.2f}s)." if av_delta > av_tolerance else "Audio and video stream durations are aligned.", "major")
            # A full decode catches truncated or malformed packets where FFmpeg can detect them.
            try:
                run_ffmpeg(["-v", "error", "-i", str(path), "-f", "null", "-"], duration=actual_duration)
                check("full_decode", "integrity", True, "FFmpeg decoded the full export without a reported error.", "critical")
            except Exception as error:
                check("full_decode", "integrity", False, f"FFmpeg reported a decode failure: {str(error)[:500]}", "critical")
            if metadata.get("has_video"):
                try:
                    black_seconds = _threshold("QC_BLACK_MIN_SECONDS", 1, 0.25, 60)
                    freeze_seconds = _threshold("QC_FREEZE_MIN_SECONDS", 3, 0.5, 120)
                    text = run_ffmpeg(["-i", str(path), "-vf", f"blackdetect=d={black_seconds}:pix_th=0.10,freezedetect=n=-60dB:d={freeze_seconds}", "-an", "-f", "null", "-"], duration=actual_duration)
                    for match in re.finditer(r"black_start:([0-9.]+).*?black_end:([0-9.]+)", text):
                        check("black_frame", "visual", False, f"Detected a black interval lasting {float(match.group(2))-float(match.group(1)):.2f}s.", "minor", float(match.group(1)))
                    for match in re.finditer(r"freeze_start:([0-9.]+).*?freeze_duration:([0-9.]+)", text):
                        check("frozen_frame", "visual", False, f"Detected a visually frozen interval lasting {float(match.group(2)):.2f}s.", "minor", float(match.group(1)))
                except Exception as error: checks.append({"name":"visual_detection","category":"visual","status":"warning","severity":"informational","message":f"Visual detection unavailable: {str(error)[:300]}","timestamp_seconds":None,"reference":None})
            if metadata.get("has_audio"):
                try:
                    silence_db = _threshold("QC_SILENCE_DB", -50, -90, -10)
                    silence_seconds = _threshold("QC_SILENCE_MIN_SECONDS", 3, 0.5, 120)
                    low_audio_db = _threshold("QC_LOW_AUDIO_MEAN_DB", -35, -90, 0)
                    text = run_ffmpeg(["-i", str(path), "-af", f"silencedetect=noise={silence_db}dB:d={silence_seconds},volumedetect", "-vn", "-f", "null", "-"], duration=actual_duration)
                    detected_silences = list(re.finditer(r"silence_start: ([0-9.]+).*?silence_duration: ([0-9.]+)", text, re.S))
                    for match in detected_silences:
                        start, length = float(match.group(1)), float(match.group(2))
                        checks.append({"name":"unexpected_silence","category":"audio","status":"warning","severity":"minor","message":f"Detected at least {length:.2f}s of near-silence; review whether intentional.","timestamp_seconds":start,"reference":None})
                        if start + length >= actual_duration - 0.5:
                            checks.append({"name":"audio_ending","category":"audio","status":"warning","severity":"minor","message":"Audio ends with detected near-silence; review whether this ending is intentional.","timestamp_seconds":start,"reference":None})
                    max_level = re.search(r"max_volume: ([\-0-9.]+) dB", text)
                    mean_level = re.search(r"mean_volume: ([\-0-9.]+) dB", text)
                    if max_level: check("audio_clipping", "audio", float(max_level.group(1)) < -0.1, f"Measured peak {max_level.group(1)} dBFS; peaks at or above 0 dBFS can clip.", "major")
                    if mean_level: check("audio_level", "audio", float(mean_level.group(1)) > low_audio_db, f"Measured mean level {mean_level.group(1)} dBFS; review levels below {low_audio_db:.1f} dBFS.", "minor")
                except Exception as error: checks.append({"name":"audio_detection","category":"audio","status":"warning","severity":"informational","message":f"Audio detection unavailable: {str(error)[:300]}","timestamp_seconds":None,"reference":None})
            execution = database.get_execution_job(report["execution_job_id"]) or {}
            operations = execution.get("operations", [])
            missing = [op for op in operations if op["kind"] in {"clip_place", "media_import", "sequence_create", "export"} and op["status"] != "succeeded"]
            expected_segments = [segment.get("segment_id") for segment in plan.get("segments", [])]
            placed_segments = [op.get("result", {}).get("segment_id") for op in operations if op["kind"] == "clip_place" and op["status"] == "succeeded"]
            missing_segments = [segment_id for segment_id in expected_segments if segment_id not in placed_segments]
            check("execution_consistency", "timeline", not missing and not missing_segments, "All required operation records and plan segments have confirmed results." if not missing and not missing_segments else f"{len(missing)} required operations are incomplete; {len(missing_segments)} plan segments lack a confirmed placement result.", "critical")
            expected_order = [op.get("result", {}).get("segment_id") for op in operations if op["kind"] == "clip_place" and op["status"] == "succeeded"]
            planned_present = [segment_id for segment_id in expected_segments if segment_id in expected_order]
            if len(planned_present) > 1:
                in_order = planned_present == [segment_id for segment_id in expected_order if segment_id in set(expected_segments)]
                check("segment_order", "timeline", in_order, "Confirmed clip operations follow the approved plan order." if in_order else "Confirmed clip operation order differs from the approved plan order.", "major")
            final_stat = path.stat()
            unchanged = final_stat.st_size == initial_stat.st_size and final_stat.st_mtime_ns == initial_stat.st_mtime_ns
            check("export_stability", "integrity", unchanged, "Export file remained unchanged during verification." if unchanged else "Export file changed while it was being verified.", "critical")
            issues = [item for item in checks if item["status"] != "passed"]
            counts = {severity: sum(1 for issue in issues if issue["severity"] == severity) for severity in ("critical", "major", "minor", "informational")}
            verified = not any(item["severity"] == "critical" for item in issues) and not any(item["status"] == "failed" and item["name"] in {"duration", "resolution", "frame_rate", "video_codec", "audio_codec", "container", "aspect_ratio", "audio_video_duration", "execution_consistency"} for item in issues)
            report_json = {"checks": checks, "issues": issues, "counts": counts, "summary": ("Technical checks passed; human review is still required." if not issues else "Technical verification completed with findings; review the listed issues before approval.") if verified else "One or more critical technical checks failed; this export cannot be approved."}
            with database.connect() as db:
                db.execute("UPDATE quality_reports SET status='completed',verified=?,sha256=?,metadata_json=?,report_json=?,error=NULL,updated_at=?,verified_at=? WHERE id=?", (int(verified), digest.hexdigest(), json.dumps(metadata), json.dumps(report_json), _now(), _now(), report_id))
        except Exception as error:
            message = str(error)[:1000]
            check_list = locals().get("checks", [])
            check_list.append({"name":"verification_process","category":"integrity","status":"failed","severity":"critical","message":message,"timestamp_seconds":None,"reference":None})
            failure_report = {"checks":check_list,"issues":[item for item in check_list if item.get("status") != "passed"],"counts":{"critical":sum(item.get("severity")=="critical" for item in check_list),"major":sum(item.get("severity")=="major" for item in check_list),"minor":sum(item.get("severity")=="minor" for item in check_list),"informational":sum(item.get("severity")=="informational" for item in check_list)},"summary":"Verification failed; this export cannot be approved."}
            with database.connect() as db: db.execute("UPDATE quality_reports SET status='failed',verified=0,report_json=?,error=?,updated_at=? WHERE id=?", (json.dumps(failure_report), message, _now(), report_id))
        finally:
            with self.lock: self.running.discard(report_id)

    def review_with_ai(self, report_id: str) -> dict[str, Any]:
        report = self.get(report_id)
        if not report or report["status"] != "completed": raise ValueError("Complete technical verification before requesting AI review.")
        revision = database.get_editing_plan_revision(report["revision_id"])
        request = database.get_editing_request(revision["request_id"]) if revision else None
        provider = OpenAIQualityReviewProvider()
        if not provider.configured: raise ValueError("AI quality review requires OPENAI_API_KEY in the backend environment.")
        plan = (revision or {}).get("plan") or {}
        references = []
        for segment in plan.get("segments", []):
            asset_id = segment.get("source_asset_id")
            if not asset_id: continue
            start, end = float(segment.get("source_in_seconds", 0)), float(segment.get("source_out_seconds", 0))
            transcript = database.get_transcript(request["project_id"], asset_id) if request else None
            scenes = database.get_visual_analysis(request["project_id"], asset_id) if request else None
            references.append({"segment_id":segment.get("segment_id"),"asset_id":asset_id,"transcript_segments":[{"start_seconds":item.get("start_seconds"),"end_seconds":item.get("end_seconds"),"text":item.get("text"),"speaker_id":item.get("speaker_id")} for item in (transcript or {}).get("segments",[]) if float(item.get("end_seconds",0))>start and float(item.get("start_seconds",0))<end][:8],"visual_scenes":[{"start_seconds":item.get("start_seconds"),"end_seconds":item.get("end_seconds"),"description":item.get("description"),"on_screen_text":item.get("on_screen_text",[])} for item in (scenes or {}).get("scenes",[]) if float(item.get("end_seconds",0))>start and float(item.get("start_seconds",0))<end][:5]})
        output = provider.review(plan=plan, analysis_references=references, original_instructions=(request or {}).get("natural_language", ""), revision_instruction=(revision or {}).get("revision_instruction", ""), report=report, execution=database.get_execution_job(report["execution_job_id"]) or {})
        review_id = str(uuid4()); now = _now()
        with database.connect() as db:
            db.execute("INSERT INTO quality_reviews(id,report_id,provider,model,status,recommendations_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)", (review_id, report_id, provider.name, provider.model, "completed", json.dumps(output), now, now))
        return {"id": review_id, "report_id": report_id, "provider": provider.name, "model": provider.model, "status": "completed", "recommendations": output, "created_at": now}

    def list_reviews(self, report_id: str) -> list[dict[str, Any]]:
        with database.connect() as db: rows = db.execute("SELECT * FROM quality_reviews WHERE report_id=? ORDER BY created_at DESC", (report_id,)).fetchall()
        return [{**dict(row), "recommendations": json.loads(row["recommendations_json"]) if row["recommendations_json"] else None} for row in rows]

    def approve(self, report_id: str) -> dict[str, Any]:
        report = self.get(report_id)
        if not report or report["status"] != "completed" or not report["verified"]: raise ValueError("Only technically verified exports without critical failures can be approved.")
        if report["approval_status"] == "revision_requested": raise ValueError("This export was rejected for revision; approve the newly exported revision instead.")
        path = Path(report["output_path"])
        if not path.is_file(): raise ValueError("Verified export is no longer accessible.")
        current_hash = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""): current_hash.update(chunk)
        if current_hash.hexdigest() != report.get("sha256"): raise ValueError("Export changed after verification; run verification again before approval.")
        with database.connect() as db:
            db.execute("UPDATE quality_reports SET approval_status='approved',updated_at=?,approved_at=? WHERE id=?", (_now(), _now(), report_id))
            db.execute("UPDATE execution_jobs SET final_approval_status='approved',updated_at=? WHERE id=?", (_now(), report["execution_job_id"]))
        return self.get(report_id) or {}

    def reject(self, report_id: str, reason: str) -> dict[str, Any]:
        if not self.get(report_id): raise ValueError("Quality report not found.")
        with database.connect() as db: db.execute("UPDATE quality_reports SET approval_status='revision_requested',updated_at=? WHERE id=?", (_now(), report_id))
        return self.get(report_id) or {}

    def request_revision(self, report_id: str, instruction: str) -> dict[str, Any]:
        report = self.get(report_id)
        if not report: raise ValueError("Quality report not found.")
        revision = database.get_editing_plan_revision(report["revision_id"])
        request = database.get_editing_request(revision["request_id"]) if revision else None
        if not request: raise ValueError("The original editing request is no longer available.")
        self.reject(report_id, instruction)
        result = media_service.revise_editing_request(request["project_id"], request["id"], instruction)
        return result

    def deliver(self, report_id: str) -> dict[str, Any]:
        report = self.get(report_id)
        if not report or report["approval_status"] != "approved" or not report.get("sha256"): raise ValueError("Approve a verified export before marking it delivered.")
        if report["delivery_status"] == "delivered": return report
        path = Path(report["output_path"])
        if not path.is_file(): raise ValueError("Approved export is no longer accessible.")
        hasher = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""): hasher.update(chunk)
        digest = hasher.hexdigest()
        if digest != report["sha256"]: raise ValueError("Export changed after verification; run verification again before delivery.")
        now = _now()
        with database.connect() as db:
            db.execute("INSERT INTO delivery_history(id,report_id,output_path,sha256,delivered_at) VALUES(?,?,?,?,?)", (str(uuid4()), report_id, str(path), digest, now))
            db.execute("UPDATE quality_reports SET delivery_status='delivered',delivered_at=?,updated_at=? WHERE id=?", (now, now, report_id))
        return self.get(report_id) or {}

    def delivery_history(self, project_id: str) -> list[dict[str, Any]]:
        with database.connect() as db:
            rows = db.execute("SELECT h.* FROM delivery_history h JOIN quality_reports q ON q.id=h.report_id JOIN execution_jobs j ON j.id=q.execution_job_id JOIN editing_plan_revisions r ON r.id=j.revision_id JOIN editing_requests e ON e.id=r.request_id WHERE e.project_id=? ORDER BY h.delivered_at DESC", (project_id,)).fetchall()
        return [dict(row) for row in rows]


quality_service = QualityService()

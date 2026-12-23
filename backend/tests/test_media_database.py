from pathlib import Path
import os

from app.storage.database import Database


def test_project_asset_and_analysis_survive_database_reopen() -> None:
    data_dir = Path(os.environ["VIDEO_APP_DATA_DIR"])
    first = Database(data_dir)
    first.initialize()
    project = first.create_project("Persistence test")
    source = data_dir / "persistence-test-source.wav"
    source.write_bytes(b"audio")
    asset = first.create_asset(f"persistence-test:{project['id']}", source, "audio")
    first.update_metadata(asset["id"], {"format": "wav", "duration": 1.25})
    first.link_asset(project["id"], asset["id"])
    first.save_analysis_result(asset["id"], "audio_extraction", "complete", {"path": "analysis.wav"})
    first.save_transcript(project["id"], asset["id"], provider="openai", model="whisper-1", status="failed", error="OPENAI_API_KEY is not configured.")
    first.save_visual_analysis(project["id"], asset["id"], provider="openai", model="gpt-5.4-mini", status="failed", error="Visual analysis requires OPENAI_API_KEY.")
    job, _ = first.create_or_get_job(project["id"], asset["id"])
    first.update_job(job["id"], status="running", stage="Audio extraction", progress=42, progress_known=True, completed_stage="Metadata extraction")

    reopened = Database(data_dir)
    reopened.initialize()
    assert reopened.get_project(project["id"])["name"] == "Persistence test"
    stored = reopened.list_media(project["id"])[0]
    assert stored["original_path"] == str(source)
    assert stored["metadata"]["duration"] == 1.25
    assert stored["analysis_results"]["audio_extraction"]["result"]["path"] == "analysis.wav"
    saved_transcript = reopened.get_transcript(project["id"], asset["id"])
    assert saved_transcript["status"] == "failed"
    assert saved_transcript["text"] == ""
    assert saved_transcript["words"] == []
    assert saved_transcript["error"] == "OPENAI_API_KEY is not configured."
    saved_visual = reopened.get_visual_analysis(project["id"], asset["id"])
    assert saved_visual["status"] == "failed"
    assert saved_visual["scenes"] == []
    assert saved_visual["error"] == "Visual analysis requires OPENAI_API_KEY."
    saved_job = reopened.list_jobs(project["id"])[0]
    assert saved_job["progress"] == 42
    assert saved_job["progress_known"] == 1
    assert saved_job["completed_stages"] == ["Metadata extraction"]

import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4


class ClosingConnection(sqlite3.Connection):
    """Treat ``with connection`` as a transaction whose connection is closed."""
    def __exit__(self, exc_type: Any, exc_value: Any, traceback: Any) -> bool:
        try:
            return bool(super().__exit__(exc_type, exc_value, traceback))
        finally:
            self.close()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Database:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.path = data_dir / "media_library.sqlite3"
        self._init_lock = threading.Lock()
        self._initialized = False

    def initialize(self) -> None:
        if self._initialized:
            return
        with self._init_lock:
            if self._initialized:
                return
            self.data_dir.mkdir(parents=True, exist_ok=True)
            with self.connect() as db:
                db.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS projects (
                        id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS settings (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS media_assets (
                        id TEXT PRIMARY KEY,
                        source_key TEXT NOT NULL UNIQUE,
                        original_path TEXT NOT NULL,
                        filename TEXT NOT NULL,
                        file_size INTEGER NOT NULL,
                        file_mtime_ns INTEGER NOT NULL,
                        media_kind TEXT NOT NULL,
                        metadata_json TEXT,
                        thumbnail_path TEXT,
                        thumbnail_status TEXT NOT NULL DEFAULT 'pending',
                        thumbnail_error TEXT,
                        analysis_status TEXT NOT NULL DEFAULT 'pending',
                        processing_error TEXT,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS project_media (
                        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                        asset_id TEXT NOT NULL REFERENCES media_assets(id) ON DELETE CASCADE,
                        added_at TEXT NOT NULL,
                        PRIMARY KEY(project_id, asset_id)
                    );
                    CREATE TABLE IF NOT EXISTS analysis_results (
                        id TEXT PRIMARY KEY,
                        asset_id TEXT NOT NULL REFERENCES media_assets(id) ON DELETE CASCADE,
                        kind TEXT NOT NULL,
                        status TEXT NOT NULL,
                        result_json TEXT,
                        error TEXT,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        UNIQUE(asset_id, kind)
                    );
                    CREATE TABLE IF NOT EXISTS processing_jobs (
                        id TEXT PRIMARY KEY,
                        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                        asset_id TEXT NOT NULL REFERENCES media_assets(id) ON DELETE CASCADE,
                        kind TEXT NOT NULL,
                        status TEXT NOT NULL,
                        progress INTEGER NOT NULL DEFAULT 0,
                        progress_known INTEGER NOT NULL DEFAULT 0,
                        stage TEXT NOT NULL DEFAULT 'queued',
                        error TEXT,
                        attempts INTEGER NOT NULL DEFAULT 0,
                        completed_stages_json TEXT NOT NULL DEFAULT '[]',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS transcripts (
                        id TEXT PRIMARY KEY,
                        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                        asset_id TEXT NOT NULL REFERENCES media_assets(id) ON DELETE CASCADE,
                        provider TEXT NOT NULL,
                        model TEXT NOT NULL,
                        status TEXT NOT NULL,
                        language TEXT,
                        text TEXT NOT NULL DEFAULT '',
                        segments_json TEXT NOT NULL DEFAULT '[]',
                        words_json TEXT NOT NULL DEFAULT '[]',
                        speakers_json TEXT NOT NULL DEFAULT '[]',
                        audio_analysis_json TEXT NOT NULL DEFAULT '{}',
                        error TEXT,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        UNIQUE(project_id, asset_id)
                    );
                    CREATE TABLE IF NOT EXISTS visual_analyses (
                        id TEXT PRIMARY KEY,
                        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                        asset_id TEXT NOT NULL REFERENCES media_assets(id) ON DELETE CASCADE,
                        provider TEXT NOT NULL,
                        model TEXT NOT NULL,
                        status TEXT NOT NULL,
                        scenes_json TEXT NOT NULL DEFAULT '[]',
                        error TEXT,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        UNIQUE(project_id, asset_id)
                    );
                    CREATE TABLE IF NOT EXISTS editing_requests (
                        id TEXT PRIMARY KEY,
                        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                        natural_language TEXT NOT NULL,
                        source_asset_ids_json TEXT NOT NULL DEFAULT '[]',
                        status TEXT NOT NULL DEFAULT 'queued',
                        error TEXT,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS editing_plan_revisions (
                        id TEXT PRIMARY KEY,
                        request_id TEXT NOT NULL REFERENCES editing_requests(id) ON DELETE CASCADE,
                        revision INTEGER NOT NULL,
                        revision_instruction TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL DEFAULT 'queued',
                        plan_json TEXT,
                        validation_json TEXT,
                        approval_status TEXT NOT NULL DEFAULT 'pending',
                        job_id TEXT,
                        error TEXT,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        UNIQUE(request_id, revision)
                    );
                    CREATE TABLE IF NOT EXISTS execution_jobs (
                        id TEXT PRIMARY KEY, revision_id TEXT NOT NULL REFERENCES editing_plan_revisions(id),
                        revision INTEGER NOT NULL, status TEXT NOT NULL, progress INTEGER NOT NULL DEFAULT 0,
                        error TEXT, attempts INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL,
                        started_at TEXT, finished_at TEXT, updated_at TEXT NOT NULL,
                        final_approval_status TEXT NOT NULL DEFAULT 'pending', warnings_json TEXT NOT NULL DEFAULT '[]'
                    );
                    CREATE TABLE IF NOT EXISTS reel_render_jobs (
                        id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                        status TEXT NOT NULL CHECK(status IN ('queued','running','completed','failed')),
                        stage_note TEXT NOT NULL DEFAULT 'Queued', output_path TEXT, duration_s REAL,
                        warnings_json TEXT NOT NULL DEFAULT '[]', summary_json TEXT NOT NULL DEFAULT '{}', error TEXT,
                        created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                    );
                    CREATE UNIQUE INDEX IF NOT EXISTS idx_execution_active_revision ON execution_jobs(revision_id)
                        WHERE status IN ('queued','preparing','waiting_for_engine','executing','paused');
                    CREATE TABLE IF NOT EXISTS execution_operations (
                        id TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES execution_jobs(id) ON DELETE CASCADE,
                        ordinal INTEGER NOT NULL, kind TEXT NOT NULL, parameters_json TEXT NOT NULL,
                        dependencies_json TEXT NOT NULL, source_refs_json TEXT NOT NULL,
                        status TEXT NOT NULL, supported INTEGER NOT NULL DEFAULT 0, error TEXT,
                        command_id TEXT, result_json TEXT, attempts INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL, UNIQUE(job_id,ordinal)
                    );
                    CREATE TABLE IF NOT EXISTS engine_commands (
                        id TEXT PRIMARY KEY, operation TEXT NOT NULL, parameters_json TEXT NOT NULL,
                        status TEXT NOT NULL, message TEXT NOT NULL, created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL, claimed_at TEXT, finished_at TEXT, result_json TEXT,
                        execution_job_id TEXT, execution_operation_id TEXT,
                        progress INTEGER NOT NULL DEFAULT 0, progress_message TEXT
                    );
                    CREATE TABLE IF NOT EXISTS quality_reports (
                        id TEXT PRIMARY KEY, execution_job_id TEXT NOT NULL UNIQUE REFERENCES execution_jobs(id),
                        revision_id TEXT NOT NULL REFERENCES editing_plan_revisions(id), output_path TEXT NOT NULL,
                        status TEXT NOT NULL DEFAULT 'queued', verified INTEGER NOT NULL DEFAULT 0,
                        sha256 TEXT, metadata_json TEXT, report_json TEXT, error TEXT,
                        approval_status TEXT NOT NULL DEFAULT 'pending', delivery_status TEXT NOT NULL DEFAULT 'not_delivered',
                        created_at TEXT NOT NULL, updated_at TEXT NOT NULL, verified_at TEXT, approved_at TEXT, delivered_at TEXT
                    );
                    CREATE TABLE IF NOT EXISTS quality_reviews (
                        id TEXT PRIMARY KEY, report_id TEXT NOT NULL REFERENCES quality_reports(id),
                        provider TEXT NOT NULL, model TEXT NOT NULL, status TEXT NOT NULL,
                        recommendations_json TEXT, error TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS delivery_history (
                        id TEXT PRIMARY KEY, report_id TEXT NOT NULL REFERENCES quality_reports(id),
                        output_path TEXT NOT NULL, sha256 TEXT NOT NULL, delivered_at TEXT NOT NULL, note TEXT
                    );
                    CREATE TABLE IF NOT EXISTS premiere_project_links (
                        project_id TEXT PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
                        premiere_project_guid TEXT NOT NULL, premiere_project_name TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_project_media_project ON project_media(project_id, added_at);
                    CREATE INDEX IF NOT EXISTS idx_jobs_project ON processing_jobs(project_id, created_at DESC);
                    """
                )
                columns = {row["name"] for row in db.execute("PRAGMA table_info(processing_jobs)")}
                if "completed_stages_json" not in columns:
                    db.execute("ALTER TABLE processing_jobs ADD COLUMN completed_stages_json TEXT NOT NULL DEFAULT '[]'")
                if "progress_known" not in columns:
                    db.execute("ALTER TABLE processing_jobs ADD COLUMN progress_known INTEGER NOT NULL DEFAULT 0")
                command_columns = {row["name"] for row in db.execute("PRAGMA table_info(engine_commands)")}
                if "result_json" not in command_columns:
                    db.execute("ALTER TABLE engine_commands ADD COLUMN result_json TEXT")
                for column in ("execution_job_id", "execution_operation_id", "progress", "progress_message"):
                    if column not in command_columns:
                        db.execute(f"ALTER TABLE engine_commands ADD COLUMN {column} TEXT")
                operation_columns = {row["name"] for row in db.execute("PRAGMA table_info(execution_operations)")}
                if "result_json" not in operation_columns:
                    db.execute("ALTER TABLE execution_operations ADD COLUMN result_json TEXT")
                job_columns = {row["name"] for row in db.execute("PRAGMA table_info(execution_jobs)")}
                if "final_approval_status" not in job_columns:
                    db.execute("ALTER TABLE execution_jobs ADD COLUMN final_approval_status TEXT NOT NULL DEFAULT 'pending'")
                if "warnings_json" not in job_columns:
                    db.execute("ALTER TABLE execution_jobs ADD COLUMN warnings_json TEXT NOT NULL DEFAULT '[]'")
                now = utc_now()
                interrupted = db.execute("SELECT id,execution_job_id,execution_operation_id,status FROM engine_commands WHERE status IN ('queued','running') AND execution_job_id IS NOT NULL").fetchall()
                for command in interrupted:
                    uncertain = command["status"] == "running"
                    message = "Premiere command was interrupted; outcome is uncertain and it was not repeated." if uncertain else "Queued Premiere command was cancelled by backend restart before it was claimed."
                    op_status = "failed" if uncertain else "cancelled"
                    db.execute("UPDATE engine_commands SET status='failed',message=?,finished_at=?,updated_at=? WHERE id=?", (message, now, now, command["id"]))
                    if command["execution_operation_id"]:
                        db.execute("UPDATE execution_operations SET status=?,error=?,updated_at=? WHERE id=? AND status IN ('queued','running')", (op_status, message, now, command["execution_operation_id"]))
                db.execute("UPDATE engine_commands SET status='failed',message='Command was interrupted while Premiere was processing it; outcome is uncertain and it was not repeated.',finished_at=?,updated_at=? WHERE status='running'", (now, now))
                db.execute("UPDATE execution_operations SET status='failed',error='Backend restarted while the Premiere operation was running; outcome is uncertain and it was not repeated.',updated_at=? WHERE status='running' AND job_id IN (SELECT id FROM execution_jobs WHERE status IN ('queued','preparing','waiting_for_engine','executing'))", (now,))
                db.execute("UPDATE execution_operations SET status='blocked',error='Backend restarted before this operation was dispatched.',updated_at=? WHERE status='queued' AND job_id IN (SELECT id FROM execution_jobs WHERE status IN ('queued','preparing','waiting_for_engine','executing'))", (now,))
                db.execute("UPDATE execution_jobs SET status='failed',error='Backend restarted while execution was active; no operation was repeated.',finished_at=?,updated_at=? WHERE status IN ('queued','preparing','waiting_for_engine','executing')", (now, now))
                reel_columns = {row["name"] for row in db.execute("PRAGMA table_info(reel_render_jobs)")}
                if "summary_json" not in reel_columns:
                    db.execute("ALTER TABLE reel_render_jobs ADD COLUMN summary_json TEXT NOT NULL DEFAULT '{}'")
                db.execute("UPDATE reel_render_jobs SET status='failed',error='Interrupted by backend restart',stage_note='Interrupted by backend restart',updated_at=? WHERE status IN ('queued','running')", (now,))
            self._initialized = True

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30, factory=ClosingConnection)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = WAL")
        return connection

    def reset_workspace(self) -> list[str]:
        """Clear app records only; source media and rendered files live outside SQLite."""
        tables = (
            "delivery_history", "quality_reviews", "quality_reports",
            "execution_operations", "engine_commands", "execution_jobs",
            "editing_plan_revisions", "editing_requests", "reel_render_jobs",
            "visual_analyses", "transcripts", "processing_jobs", "analysis_results",
            "project_media", "premiere_project_links", "media_assets", "projects", "settings",
        )
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            source_paths = [row["original_path"] for row in db.execute("SELECT original_path FROM media_assets").fetchall()]
            for table in tables:
                db.execute(f"DELETE FROM {table}")
        return source_paths

    def create_project(self, name: str) -> dict[str, Any]:
        project_id = str(uuid4())
        now = utc_now()
        with self.connect() as db:
            db.execute("INSERT INTO projects VALUES (?, ?, ?, ?)", (project_id, name.strip() or "Untitled Project", now, now))
            db.execute("INSERT INTO settings(key,value) VALUES('active_project_id', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (project_id,))
        return self.get_project(project_id)  # type: ignore[return-value]

    def ensure_default_project(self) -> dict[str, Any]:
        project = self.get_active_project()
        if project:
            return project
        projects = self.list_projects()
        if projects:
            self.activate_project(projects[0]["id"])
            return self.get_project(projects[0]["id"])  # type: ignore[return-value]
        return self.create_project("My First Project")

    def list_projects(self) -> list[dict[str, Any]]:
        with self.connect() as db:
            active = db.execute("SELECT value FROM settings WHERE key='active_project_id'").fetchone()
            active_id = active["value"] if active else None
            rows = db.execute("SELECT * FROM projects ORDER BY updated_at DESC").fetchall()
        return [{**dict(row), "is_active": row["id"] == active_id} for row in rows]

    def get_project(self, project_id: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
            active = db.execute("SELECT value FROM settings WHERE key='active_project_id'").fetchone()
        return {**dict(row), "is_active": bool(active and active["value"] == project_id)} if row else None

    def get_active_project(self) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute("SELECT p.* FROM projects p JOIN settings s ON s.value=p.id WHERE s.key='active_project_id'").fetchone()
        return {**dict(row), "is_active": True} if row else None

    def activate_project(self, project_id: str) -> bool:
        with self.connect() as db:
            exists = db.execute("SELECT 1 FROM projects WHERE id=?", (project_id,)).fetchone()
            if not exists:
                return False
            db.execute("INSERT INTO settings(key,value) VALUES('active_project_id', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (project_id,))
            db.execute("UPDATE projects SET updated_at=? WHERE id=?", (utc_now(), project_id))
        return True

    def get_asset_by_source_key(self, source_key: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM media_assets WHERE source_key=?", (source_key,)).fetchone()
        return self._asset(row) if row else None

    def create_asset(self, source_key: str, path: Path, media_kind: str) -> dict[str, Any]:
        asset_id = str(uuid4())
        stat = path.stat()
        now = utc_now()
        with self.connect() as db:
            db.execute(
                "INSERT INTO media_assets(id,source_key,original_path,filename,file_size,file_mtime_ns,media_kind,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (asset_id, source_key, str(path), path.name, stat.st_size, stat.st_mtime_ns, media_kind, now, now),
            )
        return self.get_asset(asset_id)  # type: ignore[return-value]

    def link_asset(self, project_id: str, asset_id: str) -> None:
        with self.connect() as db:
            db.execute("INSERT OR IGNORE INTO project_media(project_id,asset_id,added_at) VALUES(?,?,?)", (project_id, asset_id, utc_now()))

    def list_media(self, project_id: str) -> list[dict[str, Any]]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT a.*, pm.added_at FROM media_assets a JOIN project_media pm ON pm.asset_id=a.id WHERE pm.project_id=? ORDER BY pm.added_at DESC",
                (project_id,),
            ).fetchall()
        result = []
        for row in rows:
            asset = self._asset(row)
            asset["added_at"] = row["added_at"]
            asset["analysis_results"] = self.get_analysis_results(asset["id"])
            result.append(asset)
        return result

    def get_asset(self, asset_id: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM media_assets WHERE id=?", (asset_id,)).fetchone()
        return self._asset(row) if row else None

    def update_metadata(self, asset_id: str, metadata: dict[str, Any]) -> None:
        with self.connect() as db:
            db.execute("UPDATE media_assets SET metadata_json=?,updated_at=? WHERE id=?", (json.dumps(metadata), utc_now(), asset_id))

    def update_thumbnail(self, asset_id: str, path: str | None, status: str, error: str | None = None) -> None:
        with self.connect() as db:
            db.execute("UPDATE media_assets SET thumbnail_path=?,thumbnail_status=?,thumbnail_error=?,updated_at=? WHERE id=?", (path, status, error, utc_now(), asset_id))

    def update_analysis_status(self, asset_id: str, status: str, error: str | None = None) -> None:
        with self.connect() as db:
            db.execute("UPDATE media_assets SET analysis_status=?,processing_error=?,updated_at=? WHERE id=?", (status, error, utc_now(), asset_id))

    def save_analysis_result(self, asset_id: str, kind: str, status: str, result: dict[str, Any] | None = None, error: str | None = None) -> None:
        now = utc_now()
        with self.connect() as db:
            db.execute(
                "INSERT INTO analysis_results(id,asset_id,kind,status,result_json,error,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?) "
                "ON CONFLICT(asset_id,kind) DO UPDATE SET status=excluded.status,result_json=excluded.result_json,error=excluded.error,updated_at=excluded.updated_at",
                (str(uuid4()), asset_id, kind, status, json.dumps(result) if result is not None else None, error, now, now),
            )

    def get_analysis_results(self, asset_id: str) -> dict[str, Any]:
        with self.connect() as db:
            rows = db.execute("SELECT kind,status,result_json,error FROM analysis_results WHERE asset_id=?", (asset_id,)).fetchall()
        return {row["kind"]: {"status": row["status"], "result": json.loads(row["result_json"]) if row["result_json"] else None, "error": row["error"]} for row in rows}

    def project_has_asset(self, project_id: str, asset_id: str) -> bool:
        with self.connect() as db:
            return db.execute("SELECT 1 FROM project_media WHERE project_id=? AND asset_id=?", (project_id, asset_id)).fetchone() is not None

    def remove_project_asset(self, project_id: str, asset_id: str) -> bool:
        with self.connect() as db:
            row = db.execute("SELECT 1 FROM project_media WHERE project_id=? AND asset_id=?", (project_id, asset_id)).fetchone()
            if not row:
                return False
            active = db.execute("SELECT 1 FROM processing_jobs WHERE project_id=? AND asset_id=? AND status IN ('queued','processing') LIMIT 1", (project_id, asset_id)).fetchone()
            if active:
                raise RuntimeError("This media is still being processed. Wait for the job to finish before removing it.")
            db.execute("DELETE FROM processing_jobs WHERE project_id=? AND asset_id=?", (project_id, asset_id))
            db.execute("DELETE FROM transcripts WHERE project_id=? AND asset_id=?", (project_id, asset_id))
            db.execute("DELETE FROM visual_analyses WHERE project_id=? AND asset_id=?", (project_id, asset_id))
            db.execute("DELETE FROM project_media WHERE project_id=? AND asset_id=?", (project_id, asset_id))
            db.execute("UPDATE projects SET updated_at=? WHERE id=?", (utc_now(), project_id))
        return True

    def get_transcript(self, project_id: str, asset_id: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM transcripts WHERE project_id=? AND asset_id=?", (project_id, asset_id)).fetchone()
        if not row:
            return None
        item = dict(row)
        for column in ("segments", "words", "speakers", "audio_analysis"):
            item[column] = json.loads(item.pop(f"{column}_json"))
        return item

    def get_visual_analysis(self, project_id: str, asset_id: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM visual_analyses WHERE project_id=? AND asset_id=?", (project_id, asset_id)).fetchone()
        if not row:
            return None
        item = dict(row)
        item["scenes"] = json.loads(item.pop("scenes_json"))
        return item

    def save_visual_analysis(self, project_id: str, asset_id: str, *, provider: str, model: str, status: str, scenes: list[dict[str, Any]] | None = None, error: str | None = None) -> None:
        now = utc_now()
        with self.connect() as db:
            db.execute(
                "INSERT INTO visual_analyses(id,project_id,asset_id,provider,model,status,scenes_json,error,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(project_id,asset_id) DO UPDATE SET provider=excluded.provider,model=excluded.model,status=excluded.status,scenes_json=excluded.scenes_json,error=excluded.error,updated_at=excluded.updated_at",
                (str(uuid4()), project_id, asset_id, provider, model, status, json.dumps(scenes or []), error, now, now),
            )

    def search_visual_analyses(self, project_id: str, query: str) -> list[dict[str, Any]]:
        term = query.strip().casefold()
        with self.connect() as db:
            rows = db.execute("SELECT v.asset_id,v.scenes_json,a.filename FROM visual_analyses v JOIN media_assets a ON a.id=v.asset_id WHERE v.project_id=? AND v.status='completed'", (project_id,)).fetchall()
        matches = []
        for row in rows:
            for scene in json.loads(row["scenes_json"]):
                timestamp_values = [float(scene.get(key, 0)) for key in ("start_seconds", "end_seconds", "frame_timestamp_seconds")]
                timecodes = [f"{int(t // 3600):02d}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}" for t in timestamp_values]
                haystack = " ".join([*timecodes, *(str(value) for value in timestamp_values), scene.get("description", ""), scene.get("spoken_text", ""), scene.get("framing", ""), *scene.get("subjects", []), *scene.get("objects", []), *scene.get("actions", []), *scene.get("on_screen_text", []), *scene.get("visual_events", []), *scene.get("editing_moments", [])]).casefold()
                if term in haystack:
                    matches.append({"asset_id": row["asset_id"], "filename": row["filename"], "scene": scene})
        return matches

    def create_editing_request(self, project_id: str, natural_language: str, source_asset_ids: list[str]) -> dict[str, Any]:
        request_id, now = str(uuid4()), utc_now()
        with self.connect() as db:
            db.execute("INSERT INTO editing_requests(id,project_id,natural_language,source_asset_ids_json,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?)", (request_id, project_id, natural_language, json.dumps(source_asset_ids), "queued", now, now))
        return self.get_editing_request(request_id)  # type: ignore[return-value]

    def get_editing_request(self, request_id: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM editing_requests WHERE id=?", (request_id,)).fetchone()
        if not row:
            return None
        item = dict(row)
        item["source_asset_ids"] = json.loads(item.pop("source_asset_ids_json"))
        item["revisions"] = self.list_editing_plan_revisions(request_id)
        return item

    def list_editing_requests(self, project_id: str) -> list[dict[str, Any]]:
        with self.connect() as db:
            rows = db.execute("SELECT * FROM editing_requests WHERE project_id=? ORDER BY updated_at DESC", (project_id,)).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["source_asset_ids"] = json.loads(item.pop("source_asset_ids_json"))
            revisions = self.list_editing_plan_revisions(item["id"])
            item["revisions"] = revisions
            item["latest_revision"] = revisions[-1] if revisions else None
            result.append(item)
        return result

    def create_editing_plan_revision(self, request_id: str, instruction: str = "") -> dict[str, Any]:
        revision_id, now = str(uuid4()), utc_now()
        with self.connect() as db:
            row = db.execute("SELECT COALESCE(MAX(revision),0)+1 AS next_revision FROM editing_plan_revisions WHERE request_id=?", (request_id,)).fetchone()
            revision = int(row["next_revision"])
            db.execute("INSERT INTO editing_plan_revisions(id,request_id,revision,revision_instruction,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?)", (revision_id, request_id, revision, instruction, "queued", now, now))
            db.execute("UPDATE editing_requests SET status='queued',error=NULL,updated_at=? WHERE id=?", (now, request_id))
        return self.get_editing_plan_revision(revision_id)  # type: ignore[return-value]

    def get_editing_plan_revision(self, revision_id: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM editing_plan_revisions WHERE id=?", (revision_id,)).fetchone()
        return self._editing_plan_revision(row) if row else None

    def get_editing_plan_revision_by_job(self, job_id: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM editing_plan_revisions WHERE job_id=?", (job_id,)).fetchone()
        return self._editing_plan_revision(row) if row else None

    def list_editing_plan_revisions(self, request_id: str) -> list[dict[str, Any]]:
        with self.connect() as db:
            rows = db.execute("SELECT * FROM editing_plan_revisions WHERE request_id=? ORDER BY revision", (request_id,)).fetchall()
        return [self._editing_plan_revision(row) for row in rows]

    def set_editing_plan_job(self, revision_id: str, job_id: str) -> None:
        with self.connect() as db:
            db.execute("UPDATE editing_plan_revisions SET job_id=?,updated_at=? WHERE id=?", (job_id, utc_now(), revision_id))

    def create_execution_job(self, revision_id: str, revision: int, operations: list[dict[str, Any]], supported_kinds: set[str] | None = None, warnings: list[str] | None = None) -> dict[str, Any]:
        now, job_id = utc_now(), str(uuid4())
        supported_kinds = supported_kinds or set()
        unsupported = [op["kind"] for op in operations if op["kind"] not in supported_kinds]
        status = "failed" if unsupported else "queued"
        error = ("Execution preflight blocked unsupported operations: " + ", ".join(sorted(set(unsupported)))) if unsupported else None
        with self.connect() as db:
            active = db.execute("SELECT id FROM execution_jobs WHERE revision_id=? AND status IN ('queued','preparing','waiting_for_engine','executing','paused')", (revision_id,)).fetchone()
            if active:
                return self.get_execution_job(active["id"])  # type: ignore[return-value]
            db.execute("INSERT INTO execution_jobs(id,revision_id,revision,status,error,created_at,finished_at,updated_at,warnings_json) VALUES(?,?,?,?,?,?,?,?,?)", (job_id, revision_id, revision, status, error, now, now if unsupported else None, now, json.dumps(warnings or [])))
            for index, op in enumerate(operations):
                is_supported = op["kind"] in supported_kinds
                op_status = "queued" if is_supported else "unsupported"
                op_error = None if is_supported else "No implemented Premiere handler is available for this operation."
                db.execute("INSERT INTO execution_operations(id,job_id,ordinal,kind,parameters_json,dependencies_json,source_refs_json,status,supported,error,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (op["id"], job_id, index, op["kind"], json.dumps(op["parameters"]), json.dumps(op["dependencies"]), json.dumps(op["source_refs"]), op_status, int(is_supported), op_error, now, now))
        return self.get_execution_job(job_id)  # type: ignore[return-value]

    def create_reel_render_job(self, project_id: str) -> dict[str, Any]:
        job_id, now = str(uuid4()), utc_now()
        with self.connect() as db:
            db.execute("INSERT INTO reel_render_jobs(id,project_id,status,stage_note,created_at,updated_at) VALUES(?,?,'queued','Queued',?,?)", (job_id, project_id, now, now))
        return self.get_reel_render_job(job_id) or {}

    def update_reel_render_job(self, job_id: str, *, status: str | None = None, stage_note: str | None = None, output_path: str | None = None, duration_s: float | None = None, warnings: list[str] | None = None, summary: dict[str, Any] | None = None, error: str | None = None) -> None:
        updates: list[str] = ["updated_at=?"]
        values: list[Any] = [utc_now()]
        for column, value in (("status", status), ("stage_note", stage_note), ("output_path", output_path), ("duration_s", duration_s), ("error", error)):
            if value is not None:
                updates.append(f"{column}=?")
                values.append(value)
        if warnings is not None:
            updates.append("warnings_json=?")
            values.append(json.dumps(warnings, ensure_ascii=False))
        if summary is not None:
            updates.append("summary_json=?")
            values.append(json.dumps(summary, ensure_ascii=False))
        values.append(job_id)
        with self.connect() as db:
            db.execute(f"UPDATE reel_render_jobs SET {', '.join(updates)} WHERE id=?", values)

    def get_reel_render_job(self, job_id: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM reel_render_jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            return None
        item = dict(row)
        item["job_id"] = item["id"]
        item["warnings"] = json.loads(item.pop("warnings_json") or "[]")
        raw_summary = item.pop("summary_json", "{}")
        item["summary"] = json.loads(raw_summary or "{}") if raw_summary else {}
        return item

    def get_project_reel_render_job(self, project_id: str, job_id: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM reel_render_jobs WHERE project_id=? AND id=?", (project_id, job_id)).fetchone()
        if not row:
            return None
        item = dict(row)
        item["job_id"] = item["id"]
        item["warnings"] = json.loads(item.pop("warnings_json") or "[]")
        raw_summary = item.pop("summary_json", "{}")
        item["summary"] = json.loads(raw_summary or "{}") if raw_summary else {}
        return item

    def get_execution_plan_context(self, revision_id: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute("SELECT q.project_id FROM editing_plan_revisions r JOIN editing_requests q ON q.id=r.request_id WHERE r.id=?", (revision_id,)).fetchone()
        return dict(row) if row else None

    def set_premiere_project_link(self, project_id: str, premiere_project_guid: str, premiere_project_name: str) -> dict[str, Any]:
        now = utc_now()
        with self.connect() as db:
            db.execute("INSERT INTO premiere_project_links(project_id,premiere_project_guid,premiere_project_name,updated_at) VALUES(?,?,?,?) ON CONFLICT(project_id) DO UPDATE SET premiere_project_guid=excluded.premiere_project_guid,premiere_project_name=excluded.premiere_project_name,updated_at=excluded.updated_at", (project_id, premiere_project_guid, premiere_project_name, now))
            row = db.execute("SELECT * FROM premiere_project_links WHERE project_id=?", (project_id,)).fetchone()
        return dict(row) if row else {}

    def get_premiere_project_link(self, project_id: str) -> dict[str, Any] | None:
        with self.connect() as db: row = db.execute("SELECT * FROM premiere_project_links WHERE project_id=?", (project_id,)).fetchone()
        return dict(row) if row else None

    def get_next_execution_operation(self, job_id: str) -> dict[str, Any] | None:
        job = self.get_execution_job(job_id)
        if not job or job["status"] not in {"queued", "executing"}: return None
        completed = {op["id"] for op in job["operations"] if op["status"] == "succeeded"}
        for op in job["operations"]:
            if op["status"] == "queued" and set(op["dependencies"]).issubset(completed): return op
        return None

    def queue_execution_operation(self, job_id: str, operation_id: str, operation: str, parameters: dict[str, Any]) -> dict[str, Any] | None:
        now, command_id = utc_now(), str(uuid4())
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            op = db.execute("SELECT o.*,j.status AS job_status FROM execution_operations o JOIN execution_jobs j ON j.id=o.job_id WHERE o.id=? AND o.job_id=?", (operation_id, job_id)).fetchone()
            if not op or op["status"] != "queued" or op["job_status"] not in {"queued", "executing"}: return None
            dependencies = json.loads(op["dependencies_json"])
            for dependency in dependencies:
                dep = db.execute("SELECT status FROM execution_operations WHERE id=? AND job_id=?", (dependency, job_id)).fetchone()
                if not dep or dep["status"] != "succeeded": return None
            db.execute("INSERT INTO engine_commands(id,operation,parameters_json,status,message,created_at,updated_at,execution_job_id,execution_operation_id) VALUES(?,?,?,'queued','Waiting for Premiere panel.',?,?,?,?)", (command_id, operation, json.dumps(parameters), now, now, job_id, operation_id))
            db.execute("UPDATE execution_operations SET status='queued',command_id=?,attempts=attempts+1,updated_at=? WHERE id=?", (command_id, now, operation_id))
            db.execute("UPDATE execution_jobs SET status='executing',started_at=COALESCE(started_at,?),updated_at=? WHERE id=?", (now, now, job_id))
        return self.get_engine_command(command_id)

    def get_execution_job(self, job_id: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute("SELECT j.*,q.project_id FROM execution_jobs j JOIN editing_plan_revisions r ON r.id=j.revision_id JOIN editing_requests q ON q.id=r.request_id WHERE j.id=?", (job_id,)).fetchone()
            ops = db.execute("SELECT * FROM execution_operations WHERE job_id=? ORDER BY ordinal", (job_id,)).fetchall()
        if not row: return None
        job = dict(row)
        job["warnings"] = json.loads(job.pop("warnings_json", "[]") or "[]")
        job["operations"] = [{**dict(op), "parameters": json.loads(op["parameters_json"]), "dependencies": json.loads(op["dependencies_json"]), "source_refs": json.loads(op["source_refs_json"]), "result": json.loads(op["result_json"]) if op["result_json"] else None, "supported": bool(op["supported"])} for op in ops]
        return job

    def list_execution_jobs(self, project_id: str) -> list[dict[str, Any]]:
        with self.connect() as db:
            cleared = db.execute("SELECT value FROM settings WHERE key=?", (f"execution_history_cleared:{project_id}",)).fetchone()
            cutoff = cleared["value"] if cleared else ""
            rows = db.execute("SELECT j.id FROM execution_jobs j JOIN editing_plan_revisions r ON r.id=j.revision_id JOIN editing_requests q ON q.id=r.request_id WHERE q.project_id=? AND (j.created_at>? OR j.status IN ('queued','preparing','waiting_for_engine','executing','paused')) ORDER BY j.created_at DESC", (project_id, cutoff)).fetchall()
        return [job for row in rows if (job := self.get_execution_job(row["id"])) is not None]

    def clear_execution_history(self, project_id: str) -> str:
        cleared_at = utc_now()
        with self.connect() as db:
            db.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (f"execution_history_cleared:{project_id}", cleared_at))
        return cleared_at

    def record_engine_command(self, operation: str, parameters: dict[str, Any], execution_job_id: str | None = None, execution_operation_id: str | None = None) -> dict[str, Any]:
        command_id, now = str(uuid4()), utc_now()
        with self.connect() as db:
            db.execute("INSERT INTO engine_commands(id,operation,parameters_json,status,message,created_at,updated_at,execution_job_id,execution_operation_id) VALUES(?,?,?,'queued','Waiting for Premiere panel.',?,?,?,?)", (command_id, operation, json.dumps(parameters), now, now, execution_job_id, execution_operation_id))
        return self.get_engine_command(command_id)  # type: ignore[return-value]

    def claim_engine_command(self) -> dict[str, Any] | None:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            cutoff = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
            expired = db.execute("SELECT id,execution_job_id,execution_operation_id FROM engine_commands WHERE status='running' AND claimed_at < ?", (cutoff,)).fetchall()
            for command in expired:
                message = "Premiere command timed out; outcome is uncertain and it was not repeated."
                db.execute("UPDATE engine_commands SET status='failed',message=?,finished_at=?,updated_at=? WHERE id=?", (message, utc_now(), utc_now(), command["id"]))
                if command["execution_operation_id"]:
                    db.execute("UPDATE execution_operations SET status='failed',error=?,updated_at=? WHERE id=?", (message, utc_now(), command["execution_operation_id"]))
                    db.execute("UPDATE execution_jobs SET status='failed',error=?,finished_at=?,updated_at=? WHERE id=?", (message, utc_now(), utc_now(), command["execution_job_id"]))
            row = db.execute("SELECT id,execution_job_id,execution_operation_id FROM engine_commands WHERE status='queued' ORDER BY created_at LIMIT 1").fetchone()
            if not row: return None
            now = utc_now()
            db.execute("UPDATE engine_commands SET status='running',message='Claimed by Premiere panel.',claimed_at=?,updated_at=? WHERE id=? AND status='queued'", (now, now, row["id"]))
            if row["execution_operation_id"]:
                db.execute("UPDATE execution_operations SET status='running',updated_at=? WHERE id=? AND status='queued'", (now, row["execution_operation_id"]))
        return self.get_engine_command(row["id"])

    def finish_engine_command(self, command_id: str, success: bool, message: str, result: dict[str, Any] | None = None) -> dict[str, Any] | None:
        with self.connect() as db:
            now = utc_now()
            row = db.execute("SELECT execution_job_id,execution_operation_id FROM engine_commands WHERE id=? AND status='running'", (command_id,)).fetchone()
            if not row: return None
            cur = db.execute("UPDATE engine_commands SET status=?,message=?,result_json=?,finished_at=?,updated_at=? WHERE id=? AND status='running'", ("succeeded" if success else "failed", message[:1000], json.dumps(result) if result is not None else None, now, now, command_id))
            if not cur.rowcount: return None
            if row["execution_operation_id"]:
                op_status = "succeeded" if success else "failed"
                db.execute("UPDATE execution_operations SET status=?,error=?,result_json=?,updated_at=? WHERE id=?", (op_status, None if success else message[:1000], json.dumps(result) if result is not None else None, now, row["execution_operation_id"]))
                if not success:
                    db.execute("UPDATE execution_jobs SET status='failed',error=?,finished_at=?,updated_at=? WHERE id=?", (message[:1000], now, now, row["execution_job_id"]))
                else:
                    total = db.execute("SELECT COUNT(*) FROM execution_operations WHERE job_id=?", (row["execution_job_id"],)).fetchone()[0]
                    done = db.execute("SELECT COUNT(*) FROM execution_operations WHERE job_id=? AND status='succeeded'", (row["execution_job_id"],)).fetchone()[0]
                    progress = int(done * 100 / total) if total else 100
                    final_status = "completed" if done == total else "executing"
                    db.execute("UPDATE execution_jobs SET status=?,progress=?,finished_at=?,updated_at=? WHERE id=?", (final_status, progress, now if final_status == "completed" else None, now, row["execution_job_id"]))
        return self.get_engine_command(command_id)

    def update_engine_command_progress(self, command_id: str, progress: int, message: str) -> dict[str, Any] | None:
        now = utc_now()
        with self.connect() as db:
            row = db.execute("SELECT execution_job_id FROM engine_commands WHERE id=? AND status='running'", (command_id,)).fetchone()
            if not row: return None
            db.execute("UPDATE engine_commands SET progress=?,progress_message=?,updated_at=? WHERE id=?", (progress, message[:300], now, command_id))
            if row["execution_job_id"]:
                job_id = row["execution_job_id"]
                total = db.execute("SELECT COUNT(*) FROM execution_operations WHERE job_id=?", (job_id,)).fetchone()[0]
                done = db.execute("SELECT COUNT(*) FROM execution_operations WHERE job_id=? AND status='succeeded'", (job_id,)).fetchone()[0]
                db.execute("UPDATE execution_jobs SET progress=?,updated_at=? WHERE id=?", (min(99, int((done + progress / 100) * 100 / max(total, 1))), now, job_id))
        return self.get_engine_command(command_id)

    def get_engine_command(self, command_id: str) -> dict[str, Any] | None:
        with self.connect() as db: row = db.execute("SELECT * FROM engine_commands WHERE id=?", (command_id,)).fetchone()
        if not row: return None
        item = dict(row); item["parameters"] = json.loads(item.pop("parameters_json")); item["result"] = json.loads(item.pop("result_json")) if item.get("result_json") else None; return item

    def save_editing_plan_revision(self, revision_id: str, *, status: str, plan: dict[str, Any] | None = None, validation: dict[str, Any] | None = None, error: str | None = None) -> None:
        with self.connect() as db:
            row = db.execute("SELECT request_id FROM editing_plan_revisions WHERE id=?", (revision_id,)).fetchone()
            if not row:
                return
            now = utc_now()
            db.execute("UPDATE editing_plan_revisions SET status=?,plan_json=COALESCE(?,plan_json),validation_json=COALESCE(?,validation_json),error=?,updated_at=? WHERE id=?", (status, json.dumps(plan) if plan is not None else None, json.dumps(validation) if validation is not None else None, error, now, revision_id))
            db.execute("UPDATE editing_requests SET status=?,error=?,updated_at=? WHERE id=?", (status, error, now, row["request_id"]))

    def approve_editing_plan_revision(self, revision_id: str) -> bool:
        with self.connect() as db:
            row = db.execute("SELECT status,validation_json FROM editing_plan_revisions WHERE id=?", (revision_id,)).fetchone()
            if not row or row["status"] != "completed" or not row["validation_json"]:
                return False
            validation = json.loads(row["validation_json"])
            if not validation.get("valid"):
                return False
            db.execute("UPDATE editing_plan_revisions SET approval_status='approved',updated_at=? WHERE id=?", (utc_now(), revision_id))
        return True

    @staticmethod
    def _editing_plan_revision(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["plan"] = json.loads(item.pop("plan_json")) if item.get("plan_json") else None
        item["validation"] = json.loads(item.pop("validation_json")) if item.get("validation_json") else None
        return item

    def set_transcript_state(self, project_id: str, asset_id: str, provider: str, model: str, status: str, error: str | None = None) -> None:
        now = utc_now()
        with self.connect() as db:
            db.execute(
                "INSERT INTO transcripts(id,project_id,asset_id,provider,model,status,error,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(project_id,asset_id) DO UPDATE SET provider=excluded.provider,model=excluded.model,status=excluded.status,error=excluded.error,updated_at=excluded.updated_at",
                (str(uuid4()), project_id, asset_id, provider, model, status, error, now, now),
            )

    def save_transcript(self, project_id: str, asset_id: str, *, provider: str, model: str, status: str, text: str = "", segments: list[dict[str, Any]] | None = None, words: list[dict[str, Any]] | None = None, speakers: list[str] | None = None, language: str | None = None, audio_analysis: dict[str, Any] | None = None, error: str | None = None) -> None:
        now = utc_now()
        with self.connect() as db:
            db.execute(
                "INSERT INTO transcripts(id,project_id,asset_id,provider,model,status,language,text,segments_json,words_json,speakers_json,audio_analysis_json,error,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(project_id,asset_id) DO UPDATE SET provider=excluded.provider,model=excluded.model,status=excluded.status,language=excluded.language,text=excluded.text,segments_json=excluded.segments_json,words_json=excluded.words_json,speakers_json=excluded.speakers_json,audio_analysis_json=excluded.audio_analysis_json,error=excluded.error,updated_at=excluded.updated_at",
                (str(uuid4()), project_id, asset_id, provider, model, status, language, text, json.dumps(segments or []), json.dumps(words or []), json.dumps(speakers or []), json.dumps(audio_analysis or {}), error, now, now),
            )

    def create_or_get_job(self, project_id: str, asset_id: str, kind: str = "media_analysis") -> tuple[dict[str, Any], bool]:
        with self.connect() as db:
            row = db.execute("SELECT * FROM processing_jobs WHERE project_id=? AND asset_id=? AND kind=? ORDER BY created_at DESC LIMIT 1", (project_id, asset_id, kind)).fetchone()
            if row:
                return dict(row), False
            now = utc_now()
            job_id = str(uuid4())
            db.execute("INSERT INTO processing_jobs(id,project_id,asset_id,kind,status,progress,stage,created_at,updated_at) VALUES(?,?,?,?,'queued',0,'Queued',?,?)", (job_id, project_id, asset_id, kind, now, now))
            row = db.execute("SELECT * FROM processing_jobs WHERE id=?", (job_id,)).fetchone()
        return dict(row), True

    def create_job(self, project_id: str, asset_id: str, kind: str) -> dict[str, Any]:
        now, job_id = utc_now(), str(uuid4())
        with self.connect() as db:
            db.execute("INSERT INTO processing_jobs(id,project_id,asset_id,kind,status,progress,stage,created_at,updated_at) VALUES(?,?,?,?,'queued',0,'Queued',?,?)", (job_id, project_id, asset_id, kind, now, now))
            row = db.execute("SELECT * FROM processing_jobs WHERE id=?", (job_id,)).fetchone()
        return dict(row)

    def list_jobs(self, project_id: str) -> list[dict[str, Any]]:
        with self.connect() as db:
            rows = db.execute("SELECT j.*, a.filename, a.id AS asset_id FROM processing_jobs j JOIN media_assets a ON a.id=j.asset_id WHERE j.project_id=? ORDER BY j.created_at DESC", (project_id,)).fetchall()
        return [self._job(row) for row in rows]

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute("SELECT j.*,a.filename,a.id AS asset_id FROM processing_jobs j JOIN media_assets a ON a.id=j.asset_id WHERE j.id=?", (job_id,)).fetchone()
        return self._job(row) if row else None

    def update_job(self, job_id: str, *, status: str | None = None, progress: int | None = None, progress_known: bool | None = None, stage: str | None = None, error: str | None = None, increment_attempt: bool = False, completed_stage: str | None = None) -> None:
        assignments = ["updated_at=?"]
        values: list[Any] = [utc_now()]
        for column, value in (("status", status), ("progress", progress), ("progress_known", int(progress_known) if progress_known is not None else None), ("stage", stage), ("error", error)):
            if value is not None:
                assignments.append(f"{column}=?")
                values.append(value)
        if increment_attempt:
            assignments.append("attempts=attempts+1")
        if completed_stage:
            assignments.append("completed_stages_json=CASE WHEN EXISTS (SELECT 1 FROM json_each(completed_stages_json) WHERE value=?) THEN completed_stages_json ELSE json_insert(completed_stages_json, '$[#]', ?) END")
            values.extend((completed_stage, completed_stage))
        values.append(job_id)
        with self.connect() as db:
            db.execute(f"UPDATE processing_jobs SET {','.join(assignments)} WHERE id=?", values)

    def retry_job(self, job_id: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM processing_jobs WHERE id=?", (job_id,)).fetchone()
            if not row or row["status"] not in {"failed", "partial"}:
                return None
            db.execute("UPDATE processing_jobs SET status='queued',progress=0,progress_known=0,stage='Queued',error=NULL,updated_at=? WHERE id=?", (utc_now(), job_id))
            row = db.execute("SELECT * FROM processing_jobs WHERE id=?", (job_id,)).fetchone()
        return dict(row)

    def delete_terminal_job(self, project_id: str, job_id: str) -> bool:
        """Remove a finished processing request without deleting its media asset."""
        with self.connect() as db:
            row = db.execute("SELECT asset_id,kind,status FROM processing_jobs WHERE id=? AND project_id=?", (job_id, project_id)).fetchone()
            terminal = {"failed", "partial", "succeeded", "completed", "cancelled"}
            if not row or row["status"] not in terminal:
                return False
            if row["status"] in {"failed", "partial"} and row["kind"] == "visual_analysis":
                db.execute("UPDATE visual_analyses SET status='not_started',error=NULL,updated_at=? WHERE project_id=? AND asset_id=?", (utc_now(), project_id, row["asset_id"]))
            elif row["status"] in {"failed", "partial"} and row["kind"] == "transcription":
                db.execute("UPDATE transcripts SET status='not_started',error=NULL,updated_at=? WHERE project_id=? AND asset_id=?", (utc_now(), project_id, row["asset_id"]))
            elif row["status"] in {"failed", "partial"} and row["kind"] == "media_analysis":
                db.execute("UPDATE media_assets SET analysis_status='not_started',processing_error=NULL,updated_at=? WHERE id=?", (utc_now(), row["asset_id"]))
            deleted = db.execute("DELETE FROM processing_jobs WHERE id=? AND project_id=? AND status IN ('failed','partial','succeeded','completed','cancelled')", (job_id, project_id))
            return deleted.rowcount == 1

    def recover_interrupted_jobs(self) -> list[str]:
        with self.connect() as db:
            running = db.execute("SELECT id,project_id,asset_id,kind FROM processing_jobs WHERE status='running'").fetchall()
            now = utc_now()
            message = "Processing was interrupted when the application closed. Retry this job to continue."
            for job in running:
                db.execute("UPDATE processing_jobs SET status='failed',stage='Interrupted',error=?,updated_at=? WHERE id=?", (message, now, job["id"]))
                if job["kind"] == "transcription":
                    db.execute("UPDATE transcripts SET status='failed',error=?,updated_at=? WHERE project_id=? AND asset_id=? AND status IN ('queued','processing')", (message, now, job["project_id"], job["asset_id"]))
                elif job["kind"] == "visual_analysis":
                    db.execute("UPDATE visual_analyses SET status='failed',error=?,updated_at=? WHERE project_id=? AND asset_id=? AND status IN ('queued','processing')", (message, now, job["project_id"], job["asset_id"]))
                elif job["kind"] == "editing_plan":
                    revision = db.execute("SELECT request_id FROM editing_plan_revisions WHERE job_id=?", (job["id"],)).fetchone()
                    if revision:
                        db.execute("UPDATE editing_plan_revisions SET status='failed',error=?,updated_at=? WHERE job_id=?", (message, now, job["id"]))
                        db.execute("UPDATE editing_requests SET status='failed',error=?,updated_at=? WHERE id=?", (message, now, revision["request_id"]))
                else:
                    db.execute("UPDATE media_assets SET analysis_status='failed',processing_error=?,updated_at=? WHERE id=?", (message, now, job["asset_id"]))
            queued = db.execute("SELECT id FROM processing_jobs WHERE status='queued'").fetchall()
        return [row["id"] for row in queued]

    @staticmethod
    def _asset(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        raw_metadata = item.pop("metadata_json", None)
        item["metadata"] = json.loads(raw_metadata) if raw_metadata else None
        return item

    @staticmethod
    def _job(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["completed_stages"] = json.loads(item.pop("completed_stages_json", "[]"))
        item["progress_known"] = bool(item["progress_known"])
        return item

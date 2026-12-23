"""Backend side of the Premiere UXP bridge contract.

No Premiere API is called here. The UXP panel will heartbeat, poll commands,
and post results over the documented UXP network fetch capability.
"""

from datetime import datetime, timezone
from threading import Lock
from typing import Any
from app.media.service import database

from app.engines.base import EditingEngine, EngineUnavailable


class PremiereUxpEngine(EditingEngine):
    name = "premiere_uxp"
    heartbeat_timeout_seconds = 10

    def __init__(self) -> None:
        self._lock = Lock()
        self._last_heartbeat: datetime | None = None
        self._plugin_version: str | None = None
        self._host_version: str | None = None
        self._plugin_id: str | None = None
        self._instance_id: str | None = None
        self._project_guid: str | None = None
        self._project_name: str | None = None
        self._authorized_media_paths: list[str] = []

    def heartbeat(self, plugin_version: str, host_version: str, capabilities: list[str] | None = None, plugin_id: str = "unknown", instance_id: str = "unknown", project_guid: str | None = None, project_name: str | None = None, authorized_media_paths: list[str] | None = None) -> dict[str, Any]:
        with self._lock:
            self._last_heartbeat = datetime.now(timezone.utc)
            self._plugin_version = plugin_version
            self._host_version = host_version
            self._capabilities = sorted(set(capabilities or []))
            self._plugin_id = plugin_id
            self._instance_id = instance_id
            self._project_guid = project_guid
            self._project_name = project_name
            self._authorized_media_paths = sorted(set(authorized_media_paths or []))
        return {"status": "ok", "capabilities": self._capabilities}

    def status(self) -> dict[str, Any]:
        with self._lock:
            connected = self._last_heartbeat is not None and (
                datetime.now(timezone.utc) - self._last_heartbeat
            ).total_seconds() < self.heartbeat_timeout_seconds
            return {
                "engine": self.name,
                "connected": connected,
                "version": self._host_version,
                "plugin_version": self._plugin_version,
                "plugin_id": self._plugin_id,
                "instance_id": self._instance_id,
                "project_guid": self._project_guid,
                "project_name": self._project_name,
                "authorized_media_paths": list(self._authorized_media_paths),
                "capabilities": getattr(self, "_capabilities", []),
                "message": "UXP panel connected" if connected else "Premiere UXP panel has not connected.",
            }

    def submit(self, operation: str, parameters: dict[str, Any]) -> dict[str, Any]:
        if not self.status()["connected"]:
            raise EngineUnavailable("Premiere UXP panel is not connected.")
        if operation not in getattr(self, "_capabilities", []):
            raise ValueError(f"Unsupported engine operation: {operation}")
        return database.record_engine_command(operation, parameters)

    def claim_next(self) -> dict[str, Any] | None:
        return database.claim_engine_command()

    def complete(self, command_id: str, success: bool, message: str, result: dict[str, Any] | None = None) -> dict[str, Any]:
        command = database.finish_engine_command(command_id, success, message, result)
        if command is None: raise KeyError(command_id)
        return command

    def get_command(self, command_id: str) -> dict[str, Any] | None:
        return database.get_engine_command(command_id)

    def report_progress(self, command_id: str, progress: int, message: str) -> dict[str, Any] | None:
        return database.update_engine_command_progress(command_id, progress, message)

    @staticmethod
    def _public_command(command: dict[str, Any]) -> dict[str, Any]:
        return dict(command)


premiere_uxp_engine = PremiereUxpEngine()

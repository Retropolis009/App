"""Backend side of the Premiere bridge contract (CEP and UXP).

No Premiere API is called here. The Premiere CEP or UXP panel heartbeats,
polls commands, and posts results over the local HTTP contract.
"""

from datetime import datetime, timezone
from threading import Lock
from typing import Any
from app.media.service import database

from app.engines.base import EditingEngine, EngineUnavailable

SUPPORTED_BRIDGE_TYPES = {"premiere_uxp", "premiere_cep"}


class PremiereUxpEngine(EditingEngine):
    name = "premiere_uxp"
    heartbeat_timeout_seconds = 10

    def __init__(self) -> None:
        self._lock = Lock()
        self._last_heartbeat: datetime | None = None
        self._active_engine: str = self.name
        self._plugin_version: str | None = None
        self._host_version: str | None = None
        self._plugin_id: str | None = None
        self._instance_id: str | None = None
        self._project_guid: str | None = None
        self._project_name: str | None = None
        self._active_sequence_id: str | None = None
        self._active_sequence_name: str | None = None
        self._sequences: list[dict[str, Any]] = []
        self._capabilities: list[str] = []
        self._authorized_media_paths: list[str] = []

    def _resolve_bridge(self, bridge_type: str | None, plugin_id: str) -> str:
        if bridge_type in SUPPORTED_BRIDGE_TYPES:
            return bridge_type
        if plugin_id.endswith(".cep"):
            return "premiere_cep"
        return self.name

    def _label(self) -> str:
        return "CEP" if self._active_engine == "premiere_cep" else "UXP"

    def heartbeat(
        self,
        plugin_version: str,
        host_version: str,
        capabilities: list[str] | None = None,
        plugin_id: str = "unknown",
        instance_id: str = "unknown",
        project_guid: str | None = None,
        project_name: str | None = None,
        authorized_media_paths: list[str] | None = None,
        bridge_type: str | None = None,
        active_sequence_id: str | None = None,
        active_sequence_name: str | None = None,
        sequences: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            self._last_heartbeat = datetime.now(timezone.utc)
            self._active_engine = self._resolve_bridge(bridge_type, plugin_id)
            self._plugin_version = plugin_version
            self._host_version = host_version
            self._capabilities = sorted(set(capabilities or []))
            self._plugin_id = plugin_id
            self._instance_id = instance_id
            self._project_guid = project_guid
            self._project_name = project_name
            self._active_sequence_id = str(active_sequence_id or "") or None
            self._active_sequence_name = str(active_sequence_name or "") or None
            unique: dict[str, dict[str, Any]] = {}
            for sequence in sequences or []:
                sequence_id = str(sequence.get("id") or sequence.get("sequenceID") or "")
                if sequence_id:
                    unique[sequence_id] = {
                        **sequence,
                        "id": sequence_id,
                        "name": str(sequence.get("name") or ""),
                        "videoTracks": sequence.get("videoTracks", sequence.get("video_tracks")),
                        "audioTracks": sequence.get("audioTracks", sequence.get("audio_tracks")),
                    }
            self._sequences = list(unique.values())
            active = unique.get(self._active_sequence_id or "")
            if not active and self._active_sequence_name:
                active = next((item for item in self._sequences if item["name"] == self._active_sequence_name), None)
            if not active and self._sequences:
                active = self._sequences[0]
            if active:
                self._active_sequence_id = active["id"]
                self._active_sequence_name = active["name"] or self._active_sequence_name
            else:
                self._active_sequence_id = None
            self._authorized_media_paths = sorted(set(authorized_media_paths or []))
            return {"status": "ok", "engine": self._active_engine, "capabilities": list(self._capabilities)}

    def status(self) -> dict[str, Any]:
        with self._lock:
            connected = self._last_heartbeat is not None and (
                datetime.now(timezone.utc) - self._last_heartbeat
            ).total_seconds() < self.heartbeat_timeout_seconds
            label = self._label()
            return {
                "engine": self._active_engine,
                "connected": connected,
                "version": self._host_version,
                "plugin_version": self._plugin_version,
                "plugin_id": self._plugin_id,
                "instance_id": self._instance_id,
                "project_guid": self._project_guid,
                "project_name": self._project_name,
                "active_sequence_id": self._active_sequence_id,
                "active_sequence_name": self._active_sequence_name,
                "sequences": list(self._sequences),
                "authorized_media_paths": list(self._authorized_media_paths),
                "capabilities": list(self._capabilities),
                "message": f"{label} panel connected" if connected else "Premiere panel has not connected.",
            }

    def submit(self, operation: str, parameters: dict[str, Any]) -> dict[str, Any]:
        if not self.status()["connected"]:
            raise EngineUnavailable("Premiere panel is not connected.")
        with self._lock:
            if operation not in self._capabilities:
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

from abc import ABC, abstractmethod
from typing import Any


class EngineUnavailable(RuntimeError):
    """Raised when the selected editing engine cannot accept work."""


class EditingEngine(ABC):
    """Platform-neutral interface used by application services."""

    name: str

    @abstractmethod
    def status(self) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def submit(self, operation: str, parameters: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def claim_next(self) -> dict[str, Any] | None:
        raise NotImplementedError

    @abstractmethod
    def complete(self, command_id: str, success: bool, message: str, result: dict[str, Any] | None = None) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def get_command(self, command_id: str) -> dict[str, Any] | None:
        raise NotImplementedError

    @abstractmethod
    def report_progress(self, command_id: str, progress: int, message: str) -> dict[str, Any] | None:
        raise NotImplementedError

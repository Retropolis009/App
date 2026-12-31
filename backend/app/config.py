"""Small local environment loader; existing Windows environment wins over .env."""
import os
from pathlib import Path


def load_local_env() -> None:
    root = Path(__file__).resolve().parents[2]
    for path in (root / ".env", root / "backend" / ".env"):
        if not path.is_file():
            continue
        for raw in path.read_text(encoding="utf-8-sig").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key, value = key.strip(), value.strip()
            if value[:1] == value[-1:] and value[:1] in {"'", '"'}:
                value = value[1:-1]
            if key and key not in os.environ:
                os.environ[key] = value


load_local_env()

FASTER_WHISPER_MODEL = os.getenv("FASTER_WHISPER_MODEL", "large-v3-turbo").strip()
FASTER_WHISPER_DEVICE = os.getenv("FASTER_WHISPER_DEVICE", "auto").strip().lower()
FASTER_WHISPER_COMPUTE_TYPE = os.getenv("FASTER_WHISPER_COMPUTE_TYPE", "int8").strip().lower()
FASTER_WHISPER_TASK = os.getenv("FASTER_WHISPER_TASK", "transcribe").strip().lower()
TRANSCRIPTION_LANGUAGE = os.getenv("TRANSCRIPTION_LANGUAGE", "ur").strip()
HF_TOKEN = os.getenv("HF_TOKEN", "").strip()
START_FRESH_ON_LAUNCH = os.getenv("START_FRESH_ON_LAUNCH", "true").strip().lower() in {"1", "true", "yes", "on"}
REEL_OUTPUT_DIR = os.getenv("REEL_OUTPUT_DIR", "").strip()


def setting(name: str, default: str) -> str:
    return os.getenv(name, default).strip()


def flag(name: str, default: bool = False) -> bool:
    return setting(name, "true" if default else "false").lower() in {"1", "true", "yes", "on"}

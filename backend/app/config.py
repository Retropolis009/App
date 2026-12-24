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


def setting(name: str, default: str) -> str:
    return os.getenv(name, default).strip()


def flag(name: str, default: bool = False) -> bool:
    return setting(name, "true" if default else "false").lower() in {"1", "true", "yes", "on"}

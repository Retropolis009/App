"""Quick local app/API/key/CEP/sync health check (no transcription or plan credits)."""
import json
import os
import random
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
from app.config import load_local_env
from app.media.sync import analyze_sync
from app.media.probe import tool_status

load_local_env()
BASE = os.getenv("THEPOD_API_URL", "http://127.0.0.1:8008")


def request(url: str, headers: dict[str, str] | None = None) -> tuple[int, dict]:
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}), timeout=8) as response:
            return response.status, json.loads(response.read().decode())
    except urllib.error.HTTPError as error:
        return error.code, {}
    except (urllib.error.URLError, TimeoutError, OSError):
        return 0, {}


def wav(path: Path, samples: list[int]) -> None:
    with wave.open(str(path), "wb") as stream:
        stream.setnchannels(1); stream.setsampwidth(2); stream.setframerate(16000)
        stream.writeframes(b"".join(int(sample).to_bytes(2, "little", signed=True) for sample in samples))


def main() -> int:
    ok = True
    for name in ("ffmpeg", "ffprobe"):
        state = tool_status(name)
        print(f"{'OK' if state['available'] else 'FAIL'} {name}: {state.get('version') or state.get('error')}")
        ok &= bool(state["available"])
    key = os.getenv("OPENAI_API_KEY", "").strip()
    if key:
        code, _ = request("https://api.openai.com/v1/models", {"Authorization": f"Bearer {key}"})
        print(f"{'OK' if code == 200 else 'FAIL'} OpenAI key validation via GET /v1/models (no generation request), HTTP {code}")
        ok &= code == 200
    else:
        print("FAIL OPENAI_API_KEY missing (set Windows env var or project .env)"); ok = False
    code, engine = request(BASE + "/editing-engine/status")
    print(f"{'OK' if code == 200 and engine.get('connected') else 'WAIT'} CEP: {engine.get('message', f'HTTP {code}')}")
    try:
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory); rng = random.Random(91)
            base = [rng.randint(-14000, 14000) for _ in range(16_000 * 45)]
            delayed = [0] * 20_000 + base  # 1.25 seconds of known leading delay
            a, b = folder / "master.wav", folder / "delayed.wav"
            wav(a, base); wav(b, delayed)
            result = analyze_sync([
                {"id": "master", "filename": a.name, "original_path": str(a), "media_kind": "audio"},
                {"id": "delayed", "filename": b.name, "original_path": str(b), "media_kind": "audio"},
            ], "master")
            measured = result["clips"][1]["offset_seconds"]
            passed = measured is not None and abs(measured + 1.25) <= 0.05
            print(f"{'OK' if passed else 'FAIL'} sync known delay: expected -1.250s, measured {measured}")
            ok &= passed
    except Exception as error:
        print(f"FAIL sync accuracy check: {error}"); ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

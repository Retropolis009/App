import numpy as np

from app.media.sync import SAMPLE_RATE, _match
from app.engines.compiler import compile_plan


def test_gcc_phat_finds_known_offset():
    rng = np.random.default_rng(17)
    master = rng.normal(0, 0.2, SAMPLE_RATE * 12).astype(np.float32)
    delay = int(1.25 * SAMPLE_RATE)
    candidate = np.concatenate((np.zeros(delay, dtype=np.float32), master, np.zeros(SAMPLE_RATE, dtype=np.float32)))
    offset, confidence = _match(master, candidate)
    assert abs(offset - 1.25) <= 0.01
    assert confidence > 0.8


def test_compiler_adds_external_master_audio_to_audio_track():
    plan = {"plan_title": "sync", "source_asset_ids": ["camera"], "interpretation": {"target_duration_seconds": 8}, "segments": []}
    operations = compile_plan(plan, {"asset_id": "recorder", "duration_seconds": 30})
    imports = [item for item in operations if item["kind"] == "media_import"]
    audio = next(item for item in operations if item["kind"] == "clip_place")
    assert {item["parameters"]["asset_id"] for item in imports} == {"camera", "recorder"}
    assert audio["parameters"]["audio_track_index"] == 0
    assert audio["parameters"]["video_track_index"] == -1
    assert audio["parameters"]["source_out_seconds"] == 8

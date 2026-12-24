from app.media.podcast_switch import switch_shots


def test_switcher_holds_brief_interruption_and_uses_wide_for_crosstalk():
    rows = [
        {"speaker_id": "SPEAKER_00", "start_seconds": 0.0, "end_seconds": 4.0},
        {"speaker_id": "SPEAKER_01", "start_seconds": 1.0, "end_seconds": 1.35},  # short mm-hmm
        {"speaker_id": "SPEAKER_01", "start_seconds": 5.0, "end_seconds": 9.0},
        {"speaker_id": "SPEAKER_00", "start_seconds": 5.0, "end_seconds": 7.0},  # sustained crosstalk
    ]
    shots = switch_shots(rows, {"cam-a": "SPEAKER_00", "cam-b": "SPEAKER_01", "wide": "WIDE"}, minimum_shot_seconds=2.0, hold_seconds=0.7, target_end_seconds=9.0)
    assert shots[0]["source_asset_id"] == "cam-a"
    assert shots[0]["end_seconds"] - shots[0]["start_seconds"] >= 2.0
    assert any(shot["source_asset_id"] == "wide" and shot["speaker_id"] == "WIDE" for shot in shots)
    assert all(shot["end_seconds"] - shot["start_seconds"] >= 2.0 for shot in shots)

    tightened = switch_shots(
        [{"speaker_id": "SPEAKER_00", "start_seconds": 0.0, "end_seconds": 10.0}],
        {"cam-a": "SPEAKER_00"},
        silence_intervals=[{"start_seconds": 3.0, "end_seconds": 5.0}],
        target_end_seconds=10.0,
        tighten_silences=True,
        pause_padding_seconds=0.25,
    )
    assert tightened[0]["source_end_seconds"] == 3.25
    assert tightened[1]["source_start_seconds"] == 4.75
    assert tightened[0]["end_seconds"] == tightened[1]["start_seconds"]

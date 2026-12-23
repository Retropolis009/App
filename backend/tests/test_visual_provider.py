from pathlib import Path

import pytest

from app.media.visual_provider import OpenAIVisualProvider, VisualAnalysisError


def test_visual_provider_requires_backend_api_key(monkeypatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    provider = OpenAIVisualProvider()
    assert provider.model == "gpt-5.4-mini"
    assert provider.configured is False
    with pytest.raises(VisualAnalysisError, match="Set OPENAI_API_KEY"):
        provider.analyze_frame(Path("missing-keyframe.jpg"), 0)

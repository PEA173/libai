# backend/tests/llm/test_prompt_resolver.py
import pytest
from pathlib import Path
from app.llm.prompt.resolver import PromptResolver

class TestPromptResolver:
    def test_resolve_latest_version(self, tmp_path):
        emotion_dir = tmp_path / "emotion"
        emotion_dir.mkdir()
        (emotion_dir / "v1.yaml").write_text("name: emotion\ntemplate: test")
        resolver = PromptResolver(tmp_path)
        result = resolver.resolve("emotion", "latest")
        assert result == "test"

    def test_resolve_specific_version(self, tmp_path):
        emotion_dir = tmp_path / "emotion"
        emotion_dir.mkdir()
        (emotion_dir / "v1.yaml").write_text("name: emotion\ntemplate: v1")
        (emotion_dir / "v2.yaml").write_text("name: emotion\ntemplate: v2")
        resolver = PromptResolver(tmp_path)
        result = resolver.resolve("emotion", "v2")
        assert result == "v2"

    def test_render_with_variables(self, tmp_path):
        emotion_dir = tmp_path / "emotion"
        emotion_dir.mkdir()
        (emotion_dir / "v1.yaml").write_text("template: Hello {{name}}")
        resolver = PromptResolver(tmp_path)
        result = resolver.render("emotion", {"name": "World"})
        assert result == "Hello World"

    def test_resolve_nonexistent_type(self, tmp_path):
        resolver = PromptResolver(tmp_path)
        with pytest.raises(FileNotFoundError):
            resolver.resolve("nonexistent", "latest")

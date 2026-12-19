# -*- coding: utf-8 -*-
"""批1A 假成功止血单测：字体真伪/自动匹配保留/策略空选/金手指/Strata注册。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def test_beauty_font_rejects_readme(tmp_path):
    from app.services.beauty_font_service import BEAUTY_FONTS, is_valid_font_file
    # 得意黑 fallback 不得是 README
    for f in BEAUTY_FONTS:
        assert "README" not in (f.get("fallback_url") or "")
    fake = tmp_path / "smiley-sans.ttf"
    fake.write_bytes(b"# Smiley Sans\n" + b"x" * 4096)
    assert is_valid_font_file(fake) is False
    real = tmp_path / "real.ttf"
    real.write_bytes(b"\x00\x01\x00\x00" + b"\x00" * 4096)
    assert is_valid_font_file(real) is True


def test_cascade_sanitize_preserves_auto():
    from app.api.ai import _cascade_sanitize_config
    cfg = {
        "models": [{"id": "m1"}],
        "defaultModelId": "m1",
        "featureModelMapping": {
            "main_creation": "auto",
            "super_brain": "",
            "lightweight_inspiration": "deleted-model",
            "cover_design": "m1",
        },
    }
    out = _cascade_sanitize_config(cfg)
    assert out["featureModelMapping"]["main_creation"] == "auto"
    assert out["featureModelMapping"]["super_brain"] == ""
    assert out["featureModelMapping"]["lightweight_inspiration"] == "m1"
    assert out["featureModelMapping"]["cover_design"] == "m1"


def test_enhancement_empty_selection_respected():
    from app.core.enhancement_strategy import EnhancementStrategy, StrategyResolver
    s = EnhancementStrategy.from_dict({
        "goals": [], "boundaries": [], "context_sources": [],
        "goldfinger_secrecy": "strict", "only_scene_characters": True,
    })
    assert s.goals == [] and s.boundaries == [] and s.context_sources == []
    resolved = StrategyResolver.resolve(s)
    rules = "\n".join(resolved.boundary_rules)
    assert "金手指保密" in rules
    assert "出场角色" in rules
    # 缺失字段仍用默认（与空选区分）
    d = EnhancementStrategy.from_dict({})
    assert d.goals and d.boundaries and d.context_sources


def test_strata_save_registers_model(monkeypatch):
    import app.services.strata_engine as se
    import app.core.llm_helper as lh
    store = {"models": [], "providers": [], "runtimeConfig": {}}
    monkeypatch.setattr(lh, "load_model_config", lambda: store)
    monkeypatch.setattr(lh, "save_model_config", lambda cfg, **kw: store.update(cfg))
    se.save_config(base_url="http://127.0.0.1:8080", model="qwen-test")
    assert any(m.get("id") == "strata:qwen-test" and m.get("provider") == "strata"
               for m in store["models"])
    assert any(p.get("id") == "strata" for p in store["providers"])
    # 改选模型不重复造行
    se.save_config(model="qwen-test")
    assert len([m for m in store["models"] if m.get("id") == "strata:qwen-test"]) == 1

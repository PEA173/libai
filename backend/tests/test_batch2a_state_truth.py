# -*- coding: utf-8 -*-
"""批2A 状态说谎单测：掩码回写/健康自跳/强制联网被设置关。"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def test_masked_key_replace_keeps_stored():
    from app.api.ai import _merge_api_keys
    old = {"apiKeys": [{"keyId": "k1", "key": "sk-real-secret", "label": "主", "enabled": True}]}
    out = _merge_api_keys(old, {"apiKeys": [{"keyId": "k1", "replace": True, "key": "sk-r****cret"}]})
    assert out[0]["key"] == "sk-real-secret"


def test_masked_key_new_entry_dropped():
    from app.api.ai import _merge_api_keys
    out = _merge_api_keys({}, {"apiKeys": [{"keyId": "new", "key": "sk-a****z9"}]})
    assert out == []


def test_health_issues_no_self_goto():
    src = (Path(__file__).resolve().parents[1] / "app/services/health_diagnostics_v2.py").read_text(encoding="utf-8")
    assert 'goto="/settings/health"' not in src


def test_forced_web_search_settings_off_says_not_searched(monkeypatch):
    from app.api import ai as ai_mod
    from app.services import local_browser_search as lbs

    class Cfg:
        enabled = False
        engine = "bing"
        max_results = 5

    async def fake_load():
        return Cfg()

    monkeypatch.setattr(lbs, "load_settings", fake_load)
    results, block = asyncio.run(ai_mod._forced_web_search("最新新闻"))
    assert results == []
    assert "没有联网检索" in block
    assert "已联网检索" not in block

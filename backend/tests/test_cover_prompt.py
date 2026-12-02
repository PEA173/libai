"""AI 封面提示词：确定性模板 / 中英混合输入。"""
from __future__ import annotations

import pytest

from app.services.cover_prompt_service import generate_cover_prompt, generate_cover_prompt_async


def test_xianxia_cover_prompt_contains_core_elements():
    out = generate_cover_prompt({
        "name": "全球修仙：只有我商城降价十亿倍",
        "author": "就想搞点钱",
        "description": "一觉醒来，全球人类绑定玩家模版，登录进一个真实的修真世界。林阳发现自己的系统商城，所有商品物价贬值了十亿倍。",
        "tags": ["玄幻", "系统", "商城"],
        "category": "玄幻",
    })
    assert out["success"] is True
    assert out["genre"] == "Chinese xianxia fantasy"
    assert "system interface" in out["prompt"]
    assert "ancient sword" in out["prompt"] or "elixir" in out["prompt"]
    assert "no text" in out["prompt"]
    assert "watermark" in out["negative_prompt"]


def test_urban_female_and_string_tags():
    out = generate_cover_prompt({
        "name": "重回千禧：开局退掉百达翡丽",
        "description": "她重生回到 2000 年，决定不再为面子买单。",
        "tags": "都市,重生,女频",
        "category": "都市",
    })
    assert out["elements"]["gender"] == "female"
    assert out["genre"] == "modern Chinese urban drama"
    assert "female protagonist" in out["prompt"]


def test_no_metadata_still_returns_valid_prompt():
    out = generate_cover_prompt({})
    assert out["success"] is True
    assert out["prompt"].startswith("Chinese web novel fantasy")
    assert out["negative_prompt"]


@pytest.mark.asyncio
async def test_async_llm_enriches_but_falls_back(monkeypatch):
    async def fake_llm(**kwargs):
        return '{"prompt":"' + "A" * 120 + '","negative_prompt":"text, watermark"}'

    monkeypatch.setattr("app.core.llm_helper.call_llm", fake_llm)
    out = await generate_cover_prompt_async({"name": "测试书", "description": "系统商城"})
    assert out["source"] == "llm"
    assert len(out["prompt"]) >= 80

    async def boom(**kwargs):
        raise RuntimeError("down")

    monkeypatch.setattr("app.core.llm_helper.call_llm", boom)
    out2 = await generate_cover_prompt_async({"name": "测试书", "description": "系统商城"})
    assert out2["source"] == "template"
    assert out2["prompt"]

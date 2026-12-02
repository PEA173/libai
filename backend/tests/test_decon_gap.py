# -*- coding: utf-8 -*-
"""
test_decon_gap.py — 章纲缺口检测（审计备选A：分段边界吞章）

审计实锤（老数据《末日生存方案供应商》）：第 1/8 段止于第 8 章、第 2/8 段直接
从第 12 章起，正文 9/10/11 三章在整本 81 章章纲中无任何题名，拆书却报「成功」。

定性（代码取证）：_split_by_chapters 按整章贪心装箱、连续无中缝，物理丢章只可能
是预算截断（已由 truncated/covered_chars 如实上报）→ 缺章是模型在段边界漏抽。
修复：用注入 prompt 的同一份真实章头（chapter_anchor）逐段对账章纲章号，
缺口进 degraded 如实告知（与「章纲缺失 X/Y 段」「势力台账为空」同款发声）。

豁免路径（防误报）：中文数字章头不可解析 → 宁漏报不误报；抽样模式只覆盖窗口
（已有专属 degraded 说明）→ 不重复报警；失败段不在 seg_outlines（已有专属警告）。
"""
import re
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.services.deconstruct_engine import get_deconstruct_engine  # noqa: E402


def _full_text_arabic(n: int) -> str:
    """阿拉伯数字章头小书：每章约 910 字（头 + 正文「内容。」×300=900 字）。
    chunk_chars=8000 时贪心装箱切成两段（实测 [1-8] / [9-12]）；
    测试断言只锚「缺 N」不锚段号，装箱比例变化也不失真。"""
    return "".join(
        f"第{i}章 标题{i}\n" + "内容。" * 300 + "\n\n"
        for i in range(1, n + 1)
    )


def _full_text_chinese(n: int) -> str:
    cn = ["一", "二", "三", "四", "五", "六", "七", "八", "九", "十", "十一", "十二"]
    return "".join(
        f"第{cn[i - 1]}章 章节\n" + "正文段落。" * 30 + "\n\n"
        for i in range(1, n + 1)
    )


def _make_fake(skip=frozenset()):
    """按 prompt 中真实出现的章头号返回章纲；skip 里的整章不返回（模拟模型漏抽）。

    不按「第几段」判别——装箱比例一变段归属就漂，章头号是唯一稳定锚点。"""

    async def fake_call(system_prompt, user_prompt, on_thinking=None):
        if "剧情事件卡" in (system_prompt or ""):
            return {"cards": []}
        blob = (system_prompt or "") + (user_prompt or "")
        heads = sorted(
            {
                int(x)
                for x in re.findall(r"第\s*(\d+)\s*章", blob)
                if 1 <= int(x) <= 10000
            } - set(skip)
        )
        return {
            "segment_summary": "s",
            "chapters": [
                {"chapter_no": n, "title": f"标题{n}", "summary": "情节x"}
                for n in heads
            ],
            "entities": [], "relations": [], "foreshadows": [],
            "character_appearances": [], "factions": [], "world_rules": [],
            "weird_plots": [],
        }

    return fake_call


@pytest.mark.asyncio
async def test_segment_boundary_omission_flagged(monkeypatch):
    """模型漏掉段首章（第 9 章是第 2 段的开头）→ degraded 必须点名缺口。"""
    engine = get_deconstruct_engine()
    monkeypatch.setattr(engine, "_call_json", _make_fake(skip={9}))
    _, pipeline = await engine._deconstruct_chunked(
        book_name="缺口书",
        author="佚名",
        category="科幻",
        full_text=_full_text_arabic(12),
        active_prompt="sys",
        chunk_chars=8000,
        chunk_concurrency=1,
        force_refresh=True,
        should_cancel=lambda: False,
    )
    gaps = [d for d in pipeline["degraded"] if d.startswith("章纲缺口")]
    assert gaps, f"段边界漏抽未被检出：{pipeline['degraded']}"
    assert "缺 9" in gaps[0]  # 锚章号不锚段号：装箱比例变化不失真


@pytest.mark.asyncio
async def test_full_coverage_no_false_gap(monkeypatch):
    """两段都完整覆盖 → 不得出现章纲缺口（防误报基线）。"""
    engine = get_deconstruct_engine()
    monkeypatch.setattr(engine, "_call_json", _make_fake())
    _, pipeline = await engine._deconstruct_chunked(
        book_name="全量书",
        author="佚名",
        category="科幻",
        full_text=_full_text_arabic(12),
        active_prompt="sys",
        chunk_chars=8000,
        chunk_concurrency=1,
        force_refresh=True,
        should_cancel=lambda: False,
    )
    assert not [d for d in pipeline["degraded"] if d.startswith("章纲缺口")]


@pytest.mark.asyncio
async def test_chinese_chapter_heads_silent(monkeypatch):
    """中文数字章头不可解析（与 _chapter_ceiling 同口径）→ 宁漏报不误报。"""
    engine = get_deconstruct_engine()

    async def fake_call(system_prompt, user_prompt, on_thinking=None):
        if "剧情事件卡" in (system_prompt or ""):
            return {"cards": []}
        return {
            "segment_summary": "s",
            "chapters": [{"chapter_no": n, "title": "章节", "summary": "x"} for n in (1, 2, 3)],
            "entities": [], "relations": [], "foreshadows": [],
            "character_appearances": [], "factions": [], "world_rules": [],
            "weird_plots": [],
        }

    monkeypatch.setattr(engine, "_call_json", fake_call)
    _, pipeline = await engine._deconstruct_chunked(
        book_name="中文头书",
        author="佚名",
        category="玄幻",
        full_text=_full_text_chinese(12),
        active_prompt="sys",
        chunk_chars=8000,
        chunk_concurrency=1,
        force_refresh=True,
        should_cancel=lambda: False,
    )
    assert not [d for d in pipeline["degraded"] if d.startswith("章纲缺口")]


@pytest.mark.asyncio
async def test_sampling_mode_silent(monkeypatch):
    """抽样模式本就只覆盖窗口（已有专属 degraded 说明）→ 缺口检测不重复报警。"""
    engine = get_deconstruct_engine()

    async def fake_call(system_prompt, user_prompt, on_thinking=None):
        if "剧情事件卡" in (system_prompt or ""):
            return {"cards": []}
        return {
            "segment_summary": "s",
            "chapters": [{"chapter_no": 1, "title": "标题1", "summary": "x"}],
            "entities": [], "relations": [], "foreshadows": [],
            "character_appearances": [], "factions": [], "world_rules": [],
            "weird_plots": [],
        }

    monkeypatch.setattr(engine, "_call_json", fake_call)
    _, pipeline = await engine._deconstruct_chunked(
        book_name="抽样书",
        author="佚名",
        category="科幻",
        full_text=_full_text_arabic(12),
        active_prompt="sys",
        chunk_chars=8000,
        chunk_concurrency=1,
        sample_windows=2,
        force_refresh=True,
        should_cancel=lambda: False,
    )
    # 抽样口径提示仍在（既有行为），但章纲缺口必须沉默
    assert any("抽样" in d for d in pipeline["degraded"])
    assert not [d for d in pipeline["degraded"] if d.startswith("章纲缺口")]

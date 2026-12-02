"""
test_decon_cancel.py — 拆书取消在「段边界」生效的回归测试

用户报「点取消后面板仍在继续」，链路上有 5 个缺陷，其中最难验证的一条是引擎侧
要在**段与段之间**停手：正在流式输出的那一段拦不住，但排队中的段一律不能再发
请求（否则取消只是把结果扔掉，钱照样烧）。

这里用假的 `_call_json` 计数，断言：
1. should_cancel 翻 True 之后模型调用次数不再增长，并抛 DeconstructCancelled；
2. 不取消时所有段都会跑（防反向假绿）。
不依赖任何真实 LLM。force_refresh=True 是必须的：否则段级缓存命中会跳过
_call_json，测试就在测缓存而不是测取消（第一版就栽在这里）。
"""
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.services.deconstruct_engine import (  # noqa: E402
    DeconstructCancelled,
    get_deconstruct_engine,
)


def _fake_segment(seq: int) -> dict:
    """最小可用的段级章纲返回（引擎只读这些键，缺字段有 or [] 兜底）"""
    return {
        "segment_summary": f"第{seq}单元",
        "chapters": [{"chapter_no": seq, "title": f"第{seq}章", "summary": "x"}],
        "entities": [],
        "relations": [],
        "foreshadows": [],
        "character_appearances": [],
        "factions": [],
        "world_rules": [],
        "weird_plots": [],
    }


def _chapter_text(chapters: int) -> str:
    """造 N 章正文（每章内容互不相同，避免切出来的段互为重复）"""
    return "".join(
        f"第{i}章 情节{i}\n" + (f"内容{i}。" * 800) + "\n\n" for i in range(1, chapters + 1)
    )


@pytest.fixture
def engine():
    return get_deconstruct_engine()


@pytest.mark.asyncio
async def test_cancel_stops_further_segment_calls(engine, monkeypatch):
    calls = {"n": 0}
    state = {"cancel": False}

    async def fake_call(system_prompt, user_prompt, on_thinking=None):
        calls["n"] += 1
        if calls["n"] >= 2:
            state["cancel"] = True  # 第 2 段回完即请求取消
        return _fake_segment(calls["n"])

    monkeypatch.setattr(engine, "_call_json", fake_call)

    with pytest.raises(DeconstructCancelled) as exc:
        await engine._deconstruct_chunked(
            book_name="取消测试书",
            author="佚名",
            category="都市",
            full_text=_chapter_text(8),
            active_prompt="sys",
            chunk_chars=8000,
            chunk_concurrency=1,
            force_refresh=True,
            should_cancel=lambda: state["cancel"],
        )
    assert calls["n"] == 2, f"取消后仍在调用模型：{calls['n']} 次"
    assert "2/" in str(exc.value) and "缓存" in str(exc.value), str(exc.value)


@pytest.mark.asyncio
async def test_without_cancel_all_segments_run(engine, monkeypatch):
    calls = {"n": 0}

    async def fake_call(system_prompt, user_prompt, on_thinking=None):
        calls["n"] += 1
        return _fake_segment(calls["n"])

    monkeypatch.setattr(engine, "_call_json", fake_call)
    stats: dict = {}
    genes = await engine._deconstruct_chunked(
        book_name="取消测试书B",
        author="佚名",
        category="都市",
        full_text=_chapter_text(8),
        active_prompt="sys",
        chunk_chars=8000,
        chunk_concurrency=1,
        force_refresh=True,
        stats=stats,
        should_cancel=lambda: False,
    )
    chunks = stats.get("chunks") or 0
    assert chunks >= 2, "样本没切成多段，测试无效"
    assert calls["n"] >= chunks, f"段数 {chunks} 但只调了 {calls['n']} 次"
    assert genes is not None

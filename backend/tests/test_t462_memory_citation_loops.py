"""T-462 回归钉：引用校验闭环（L5）与记忆写入闭环（L6）。

两处断点的真机取证（隔离实例，见 docs/T-462-记忆与引用闭环.md）：

L5 · done 帧 citations={total:1, verified:1, missing:[]}，而回答点名的两条路径里
     有一条是假的 —— 假的那条**裸写在正文里**（不在反引号 / 链接 / 「来源：」之后），
     T-400 的抽取规则把它整条丢掉了，于是 missing 永远是空 ⇒ 界面不出「引用没找到」，
     校验等于没生效。本文件钉住「裸写也回查」以及「保守性没有因此松动」。

L6 · done 帧 memory_written=true，并且 /api/ai/memory/list 真的查得到那一条。
     写入侧的行为由 tests/test_t390_unverified_and_memory.py 逐条钉住，
     这里只钉本单新增的两件事：① 白名单扩展名的裸路径进回查；② 显式「记住」标记
     同时出现在记忆库内容与接口返回里（同一份库，不是两张表）。
"""

import asyncio

import pytest

from app.api import ai as ai_api
from app.core import citation_checker as cc
from app.core.episodic_memory import EpisodicMemory


def _tree(root, files):
    """在临时根下真建文件（回查走的是 os.path.exists，不许用假对象糊过去）。"""
    for rel in files:
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("x", encoding="utf-8")


# ------------------------------------------------------------------ L5 引用回查

#: 真机那一轮的正文（一真一假，假的那条裸写在正文里）
REAL_ANSWER = (
    "实现位置在 `ui-frontend/src/App.tsx`，以及 backend/app/不存在的模块.ts。"
)


def test_bare_fake_path_reaches_missing(monkeypatch, tmp_path):
    """裸写的假路径必须进 missing（这条红了就等于「引用校验没生效」又回来了）。"""
    _tree(tmp_path, ["ui-frontend/src/App.tsx"])

    report = asyncio.run(cc.check_citations(REAL_ANSWER, roots=[tmp_path]))

    assert report["total"] == 2, report
    assert report["verified"] == 1, report
    assert report["missing"] == ["backend/app/不存在的模块.ts"], report


def test_acceptance_path_from_ticket(monkeypatch, tmp_path):
    """工单里的验收路径：docs/this_file_does_not_exist_12345.md（裸写）也必须被点出来。"""
    answer = "改动写进 docs/this_file_does_not_exist_12345.md 里了。"

    report = asyncio.run(cc.check_citations(answer, roots=[tmp_path]))

    assert report["missing"] == ["docs/this_file_does_not_exist_12345.md"], report


def test_two_paths_joined_by_chinese_do_not_become_one_path():
    """两条路径被汉字连写时只认前一条（否则会拼出一条不存在的路径 = 假报「没找到」）。"""
    items = cc.extract_citations("改动在 backend/app/x.ts和ui-frontend/src/App.tsx")
    assert [i["value"] for i in items] == ["backend/app/x.ts"]


def test_verified_bare_path_does_not_produce_hint(tmp_path):
    """真的裸写路径 ⇒ verified，不进 missing（不许把真的说成没找到）。"""
    _tree(tmp_path, ["backend/app/api/ai.py"])

    report = asyncio.run(cc.check_citations("改的是 backend/app/api/ai.py。", roots=[tmp_path]))

    assert report == {"total": 1, "verified": 1, "missing": [], "unreachable": []}


@pytest.mark.parametrize(
    "text",
    [
        "他/她说 he/she 都行。",
        "比例是 a/b。",
        "日期 2024/10/25 那天。",
        "and/or 都接受。",
        "HTTP 404/500 都算失败。",
        "看 build/output 目录。",
        "见 docs/说明 那一节。",
    ],
)
def test_conservatism_not_loosened(text):
    """白名单扩展名之外的正文 token 一条都不抽（T-400 的保守口径没被动过）。"""
    assert cc.extract_citations(text) == []


# ------------------------------------------------------------------ L6 记忆写入

def _fresh_memory(monkeypatch, tmp_path) -> EpisodicMemory:
    mem = EpisodicMemory(base_dir=str(tmp_path / "mem"))
    import app.core.episodic_memory as em

    monkeypatch.setattr(em, "get_episodic_memory", lambda: mem)
    return mem


def test_explicit_marker_is_written_and_listed(monkeypatch, tmp_path):
    """说「记住 MEM-T462-001」⇒ memory_written=True 且 list_recent 里查得到（同一份库）。"""
    mem = _fresh_memory(monkeypatch, tmp_path)

    ok = asyncio.run(
        ai_api._remember_assistant_turn("记住 MEM-T462-001", "好，记下了。", None, "sess-t462")
    )

    assert ok is True
    rows = mem.list_recent(20)
    assert any("MEM-T462-001" in (r.get("content") or "") for r in rows), rows


def test_forced_episode_carries_full_importance(monkeypatch, tmp_path):
    """显式要求记住时兜底写入必须是 importance=1.0 那条（重要性阈值不得吞掉它）。"""
    mem = _fresh_memory(monkeypatch, tmp_path)
    import app.services.assistant_context as ac

    async def _filtered(*_a, **_k):
        return False

    monkeypatch.setattr(ac, "record_chat_turn_memory", _filtered)

    ok = asyncio.run(
        ai_api._remember_assistant_turn("记住 MEM-T462-002", "好", None, "sess-t462-b")
    )

    assert ok is True
    row = next(r for r in mem.list_recent(10) if "MEM-T462-002" in (r.get("content") or ""))
    assert float(row["importance"]) == 1.0, row
    assert "explicit_remember" in (row.get("tags") or ""), row

"""T-225：「读不到」不许说成某个具体原因（B 类 · 状态撒谎）。

钉住 6 处里的 3 处（后端侧）：
  1) commercial_benchmark._category_sample_n / category_sample_count：
     读库抛异常 ⇒ None（不是 0）；调用方文案变"读不到语料"，不说"样本不足（0/20）"。
  2) creation_trend_service：LLM 未配置 / 超时 / 模型报错 三者可区分
     （ai_not_configured / ai_timeout / ai_error），不再一律塌成 source=heuristic。
  3) ranking.py::_sync_state 读失败 ⇒ _freshness 带 state_error（不再是"没同步记录"）。

反向验证：把任一处改回"某个具体原因"，本文件对应的用例必须变红。
"""
from __future__ import annotations

import asyncio
import json

import pytest

from app.services import commercial_benchmark as bench
from app.services import creation_trend_service as svc


def _not_a_db(tmp_path):
    """一个存在但根本不是 sqlite 库的文件：打开/查询必然抛 sqlite 异常。"""
    p = tmp_path / "broken_crawler.db"
    p.write_text("这不是数据库，只是一段文本", encoding="utf-8")
    return str(p)


# ===================== 1) 读不到语料 ≠ 0 本语料 =====================

def test_category_sample_n_returns_none_on_sqlite_error(tmp_path):
    """c) 旧实现任何 sqlite 异常 return 0（=「这分类没语料」）；现在必须返回 None。"""
    got = bench._category_sample_n("西方奇幻", _not_a_db(tmp_path))
    assert got is None, f"读不到必须是 None，不能是 {got!r}（0 会被读成'没语料'）"


def test_category_sample_count_propagates_none(tmp_path):
    """c) 公开计数同样不许把异常翻译成 0（带 platform 与不带 platform 两条路径）。"""
    bad = _not_a_db(tmp_path)
    assert bench.category_sample_count("西方奇幻", None, bad) is None
    assert bench.category_sample_count("西方奇幻", "fanqie", bad) is None


def test_missing_db_file_is_still_zero_not_none(tmp_path):
    """对照：库里根本没有文件 = 确实没语料（0 是事实），这条不许被"读不到"吃掉。"""
    missing = str(tmp_path / "nope.db")
    assert bench._category_sample_n("西方奇幻", missing) == 0


def test_brief_unavailable_says_unreadable_not_too_few(tmp_path, monkeypatch):
    """c) 调用方文案：读不到语料时说"读不到"，不说"样本不足（N/M 本）"。"""
    monkeypatch.setattr(
        bench, "board_corpus_status",
        lambda db_path=None: {"available": True, "reason": "", "path": "", "sample_titles": 3, "sample_intros": 0},
    )
    text = bench._brief_unavailable("西方奇幻", _not_a_db(tmp_path))
    assert "没读到" in text or "读不到" in text, text
    assert "样本不足（" not in text, text
    assert "0/%d" % bench.MIN_SAMPLE not in text, text


# ===================== 2) AI 没成要分成三种 =====================

BOOKS = [
    {"name": f"西方奇幻样本{i}", "author": "甲", "tags": ["魔法", "骑士"], "description": "城堡里的代价。"}
    for i in range(30)
]


@pytest.fixture()
def board_db(board_corpus_path, monkeypatch):
    """指向隔离的榜单语料库（真快照），避免读到本机活库。"""
    from app.core import paths

    monkeypatch.setattr(paths, "CRAWLER_DB_PATH", board_corpus_path)
    return board_corpus_path


@pytest.fixture()
def isolated_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(svc, "CACHE_DIR", tmp_path)
    return tmp_path


async def _run(monkeypatch, monkeypatch_llm, *, ready=True):
    monkeypatch.setattr(svc, "_ai_channel_ready", lambda *a, **k: ready)
    monkeypatch.setattr("app.core.llm_helper.call_llm", monkeypatch_llm)
    return await svc.generate_creation_trend(
        BOOKS, platform="fanqie", rank_type="阅读榜", gender="male",
        category="西方奇幻", data_as_of="2026-10-30", force=True,
    )


@pytest.mark.asyncio
async def test_ai_not_configured_is_named(board_db, isolated_cache, monkeypatch):
    """b) 没配 key ⇒ ai_unavailable_reason=ai_not_configured（以前后端从不发这个原因）。"""
    async def boom(**kwargs):  # 不该被调用
        raise AssertionError("未配置 AI 时不许真的去调模型")

    out = await _run(monkeypatch, boom, ready=False)
    assert out["source"] == "heuristic"
    assert out["ai_unavailable_reason"] == "ai_not_configured"
    assert out["available"] is True  # 本地兜底内容照给，样本够


@pytest.mark.asyncio
async def test_ai_timeout_is_named(board_db, isolated_cache, monkeypatch):
    """b) 超时 ⇒ ai_timeout（不是"模型报错"，也不是"未配置"）。"""
    async def slow(**kwargs):
        raise asyncio.TimeoutError()

    out = await _run(monkeypatch, slow)
    assert out["ai_unavailable_reason"] == "ai_timeout"
    assert out["source"] == "heuristic"


@pytest.mark.asyncio
async def test_ai_error_is_named(board_db, isolated_cache, monkeypatch):
    """b) 模型报错 ⇒ ai_error（与超时、未配置三者可区分）。"""
    async def boom(**kwargs):
        raise RuntimeError("model down")

    out = await _run(monkeypatch, boom)
    assert out["ai_unavailable_reason"] == "ai_error"


@pytest.mark.asyncio
async def test_ai_success_has_no_unavailable_reason(board_db, isolated_cache, monkeypatch):
    """对照：AI 用上了 ⇒ 原因是 None（不能把"成功"也标成某种没成）。"""
    payload = {
        "report": {"headline": "市场判断", "overview": "主叙事"},
        "hotWords": [{"word": "数值贬值", "reason": "为什么热", "usage": "怎么写"}],
        "inspirations": [],
    }

    async def ok(**kwargs):
        return json.dumps(payload, ensure_ascii=False)

    out = await _run(monkeypatch, ok)
    assert out["source"] == "llm"
    assert out["ai_unavailable_reason"] is None


@pytest.mark.asyncio
async def test_three_reasons_are_distinct(board_db, isolated_cache, monkeypatch):
    """b) 三者可区分：三个原因互不相同，且都在枚举里。"""
    async def boom(**kwargs):
        raise RuntimeError("model down")

    async def slow(**kwargs):
        raise asyncio.TimeoutError()

    a = await _run(monkeypatch, boom, ready=False)      # 未配置
    b = await _run(monkeypatch, slow)                   # 超时
    c = await _run(monkeypatch, boom)                   # 模型报错
    reasons = [a["ai_unavailable_reason"], b["ai_unavailable_reason"], c["ai_unavailable_reason"]]
    assert len(set(reasons)) == 3, reasons
    assert set(reasons) <= set(svc.AI_UNAVAILABLE_REASONS)


# ===================== 3) 同步状态读不到 ≠ 没同步过 =====================

def test_sync_state_failure_carries_error(monkeypatch):
    """f) 读调度状态失败时 _sync_state 必须说"读不到"，不是返回 {}。"""
    from app.api import ranking as ranking_api

    def boom():
        raise RuntimeError("state file locked")

    monkeypatch.setattr(ranking_api.ranking_scheduler, "sync_state", boom)
    state = ranking_api._sync_state()
    assert state.get("error") == ranking_api.SYNC_STATE_UNREADABLE
    assert state != {}


def test_freshness_exposes_state_error(monkeypatch):
    """f) _freshness 不许把"读不到"算成"没同步过"：响应里要看得出读不到。"""
    from app.api import ranking as ranking_api

    def boom():
        raise RuntimeError("state file locked")

    monkeypatch.setattr(ranking_api.ranking_scheduler, "sync_state", boom)
    info = ranking_api._freshness(None, source="empty")
    assert info["state_error"] == ranking_api.SYNC_STATE_UNREADABLE
    # 数据本身没有任何快照，这条判定照旧（不许因为状态读不到就编一个"同步正常"）
    assert info["stale"] is True
    assert info["stale_reason"] == "no_snapshot"


def test_freshness_has_no_state_error_when_readable(monkeypatch):
    """对照：状态读得到时不打 state_error（不能把正常也说成读不到）。"""
    from app.api import ranking as ranking_api

    monkeypatch.setattr(
        ranking_api.ranking_scheduler, "sync_state",
        lambda: {"last_sync_error": None, "last_sync_attempt_at": None},
    )
    info = ranking_api._freshness(None, source="empty")
    assert "state_error" not in info


@pytest.mark.asyncio
async def test_creation_trend_route_keeps_ai_reason(board_db, monkeypatch):
    """b) 路由不许把服务层刚说清的原因丢掉。"""
    from app.api import ranking as ranking_api

    async def fake_generate(books, **kwargs):
        return {
            "success": True, "source": "heuristic", "headline": "市场判断",
            "ai_unavailable_reason": "ai_not_configured",
            "data_as_of": kwargs.get("data_as_of") or "",
        }

    monkeypatch.setattr(svc, "generate_creation_trend", fake_generate)
    monkeypatch.setattr(
        ranking_api.ranking_scheduler, "sync_state",
        lambda: {"last_sync_error": None, "last_sync_attempt_at": None},
    )
    out = await ranking_api.get_creation_trend(
        platform="fanqie", rank_type="阅读榜", gender="male", category="西方奇幻",
        force=False, date_str="",
    )
    assert out["ai_unavailable_reason"] == "ai_not_configured"

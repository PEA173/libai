"""T-222：趋势响应的可用性字段必须说真话（不许把"没生成"说成"样本不足"）。

钉住四件事：
  1) available / sample_count / min_sample / unavailable_reason 四个字段必须都在；
  2) sample_count 是榜单库现算的真实在榜条数（不是字面量）——测试自己再查一遍库对照；
  3) unavailable_reason 只能取枚举里的值，"样本不足"只可能在 too_few_samples 里出现；
  4) 没有快照 = empty_corpus / upstream_failed，不能说成"样本不足"。

数据来源：tests/conftest.py 的 board_corpus_path（真榜快照装成的隔离 crawler.db），
不读 backend/data/crawler.db（那是活爬取产物，测试进程被硬禁止连接）。
"""
from __future__ import annotations

import sqlite3

import pytest

from app.services import creation_trend_service as svc


def _db_count(db_path, category: str, platform: str = "fanqie") -> int:
    """测试自己直接查库，不引用被测实现，防止"两边一起写错"。"""
    con = sqlite3.connect("file:%s?mode=ro" % db_path, uri=True)
    try:
        cols = {r[1] for r in con.execute("PRAGMA table_info(ranking_books)")}
        if "platform" in cols:
            row = con.execute(
                "select count(*) from ranking_books where category=? and platform=? "
                "and name is not null and name<>''",
                (category, platform),
            ).fetchone()
        else:
            row = con.execute(
                "select count(*) from ranking_books where category=? and name is not null and name<>''",
                (category,),
            ).fetchone()
    finally:
        con.close()
    return int(row[0] or 0)


@pytest.fixture()
def board_db(board_corpus_path, monkeypatch):
    """把被测代码指向隔离的榜单语料库（真快照，不是编的）。"""
    from app.core import paths

    monkeypatch.setattr(paths, "CRAWLER_DB_PATH", board_corpus_path)
    return board_corpus_path


BOOKS = [
    {"name": f"西方奇幻样本{i}", "author": "甲", "tags": ["魔法", "骑士", "王权"],
     "description": "城堡里的代价。"}
    for i in range(30)
]


@pytest.fixture()
def isolated_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(svc, "CACHE_DIR", tmp_path)
    return tmp_path


@pytest.mark.asyncio
async def test_sample_count_is_real_in_board_count(board_db, isolated_cache, monkeypatch):
    """f) sample_count 必须等于该分类在榜条数（现算），不是写死的 0/20。"""
    from app.services.commercial_benchmark import MIN_SAMPLE, category_sample_count

    expected = _db_count(board_db, "西方奇幻")
    assert expected > MIN_SAMPLE, "语料里该分类样本应当够用"
    # 同一份语料，被测函数要给出同一个数
    assert category_sample_count("西方奇幻", "fanqie") == expected

    async def boom(**kwargs):
        raise RuntimeError("model down")

    monkeypatch.setattr("app.core.llm_helper.call_llm", boom)
    out = await svc.generate_creation_trend(
        BOOKS, platform="fanqie", rank_type="阅读榜", gender="male",
        category="西方奇幻", data_as_of="2026-10-30",
    )
    assert out["sample_count"] == expected
    assert out["min_sample"] == MIN_SAMPLE
    assert out["available"] is True
    assert out["unavailable_reason"] is None
    assert out["source"] == "heuristic"
    assert out["snapshot_count"] == len(BOOKS)


@pytest.mark.asyncio
async def test_too_few_samples_carries_counts(board_db, monkeypatch):
    """b 的后端面：真不足时才说样本不足，且带真实计数与阈值。"""
    from app.services.commercial_benchmark import MIN_SAMPLE

    monkeypatch.setattr(
        "app.services.commercial_benchmark.category_sample_count", lambda *a, **k: 3
    )
    info = svc.build_availability(len(BOOKS), "西方奇幻", "fanqie")
    assert info["available"] is False
    assert info["unavailable_reason"] == "too_few_samples"
    assert info["sample_count"] == 3
    assert info["min_sample"] == MIN_SAMPLE


@pytest.mark.asyncio
async def test_empty_books_is_empty_corpus_not_too_few(board_db, isolated_cache):
    """4) 没快照 = empty_corpus；这是"没生成"，不是"样本不足"。"""
    out = await svc.generate_creation_trend(
        [], platform="fanqie", rank_type="阅读榜", gender="male", category="西方奇幻",
    )
    assert out["available"] is False
    assert out["unavailable_reason"] == "empty_corpus"
    assert isinstance(out["sample_count"], int)
    assert isinstance(out["min_sample"], int)


def test_unavailable_reason_enum_is_closed():
    """3) 原因只能是枚举里的值，前端逐条有人话。"""
    assert set(svc.UNAVAILABLE_REASONS) == {
        "empty_corpus", "too_few_samples", "ai_not_configured", "upstream_failed", "structure_changed",
    }


@pytest.mark.asyncio
async def test_route_response_has_availability_fields(board_db, monkeypatch):
    """1) 真实路由响应必须带四个字段，且计数与库一致。"""
    from app.api import ranking as ranking_api

    async def fake_generate(books, **kwargs):
        return {
            "success": True,
            "source": "heuristic",
            "headline": "市场判断",
            "data_as_of": kwargs.get("data_as_of") or "",
        }

    monkeypatch.setattr(svc, "generate_creation_trend", fake_generate)
    out = await ranking_api.get_creation_trend(
        platform="fanqie", rank_type="阅读榜", gender="male", category="西方奇幻",
        force=False, date_str="",
    )
    for key in ("available", "sample_count", "min_sample", "unavailable_reason"):
        assert key in out, f"响应缺字段 {key}"
    assert out["sample_count"] == _db_count(board_db, "西方奇幻")
    assert out["min_sample"] >= 1
    if out["available"]:
        assert out["unavailable_reason"] is None
    else:
        assert out["unavailable_reason"] in svc.UNAVAILABLE_REASONS


def test_trend_total_budget_clamped(monkeypatch):
    """总时限必须有界：默认 300，环境变量再大也封顶 360（前端超时 400 前必有终点）。"""
    monkeypatch.delenv("CREATION_TREND_TOTAL_TIMEOUT", raising=False)
    assert svc._trend_total_budget() == 300.0
    monkeypatch.setenv("CREATION_TREND_TOTAL_TIMEOUT", "99999")
    assert svc._trend_total_budget() == 360.0
    monkeypatch.setenv("CREATION_TREND_TOTAL_TIMEOUT", "abc")
    assert svc._trend_total_budget() == 300.0


@pytest.mark.asyncio
async def test_generate_trend_outer_timeout_is_explicit(monkeypatch):
    """生成卡死时外层总时限兜底：明示超时可重试，不无限转圈。"""
    import asyncio as _aio

    async def _hang(books, **kwargs):
        await _aio.sleep(30)
        return {"success": True}

    monkeypatch.setattr(svc, "_generate_creation_trend_impl", _hang)
    monkeypatch.setattr(svc, "_trend_total_budget", lambda: -59.0)
    res = await svc.generate_creation_trend(
        [{"name": "书甲"}], platform="fanqie", category="西方奇幻",
        rank_type="新书榜", gender="male", data_as_of="2026-12-22")
    assert res["success"] is False
    assert res["unavailable_reason"] == "upstream_failed"
    assert "超时" in res["message"]

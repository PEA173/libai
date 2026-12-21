# -*- coding: utf-8 -*-
"""长篇残留线C：空模板章重号 / 模型名假回显 / AI续写爽点消解质检。

复现口径来自 .work-creation-flow/long/report-long.md：
- 建书自带空「第一章」chapter_number=1，自建第1章重号、UI 显示第2章、导出带空章；
- /ai/continue 返回 model=qwen2.5:7b（请求默认值回显），实际模型是配置解析出的 agnes；
- 续写把 300 块药钱压力免费化解、无打脸兑现、编造「之前拆过三块铁皮」，无质检发现。
"""
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.ai import router as ai_router
from app.api.novel import router as novel_router

EXISTING = (
    "林烬被扔出避难所大门，怀里只剩半块发霉的饼。守卫队长周彪把他的通行牌踩进泥里，"
    "当众嘲笑他是废物。妹妹在城外棚屋发烧，退烧药三百块，他只有十七块，根本买不起。"
    "他走进辐射残骸堆，变异鼠扑来，他抓起锈刀捅出去——叮，检测到可拆解残骸，"
    "拆解获得词条：锋利（白），是否合成？合成！锈迹剥落，寒光一闪，变异鼠头颅滚落。"
    "他抬头看向整片残骸堆：全是词条。"
)

DISSOLVED = (
    "胖子药贩子看着他，忽然心软了，把一包退烧药塞进他怀里：拿去吧，不要钱，算我送你的。"
    "林烬愣住了，连声道谢。胖子摆摆手，说之前拆过三块铁皮的人他见多了，不差这一包药。"
    "他抱着药往棚屋走，心里暖暖的，觉得这世上还是好人多。妹妹吃了药，烧慢慢退了。"
    "他坐在床边，望着窗外的残骸堆，决定明天再去看看。"
)

PAYOFF = (
    "他拖着变异鼠的尸体回到药摊前，把锋利词条合成的锈刀往柜台上一拍，刀锋切开铁皮柜台。"
    "周彪的笑僵在脸上，围观的人倒吸一口凉气。药贩子当场出价二百块收刀，林烬摇头："
    "三百，少一分不卖。药贩子咬牙掏钱，他买下退烧药，又当众把通行牌从泥里捡回来，"
    "周彪脸色铁青却不敢再拦。系统提示：词条合成熟练度提升，锋利（白）进阶在即。"
)


@pytest.fixture(autouse=True)
def _init_tables():
    import asyncio

    from app.core.database import init_db_tables

    asyncio.run(init_db_tables())


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(novel_router, prefix="/api")
    app.include_router(ai_router, prefix="/api")
    return TestClient(app)


def _create_novel(client: TestClient, title: str) -> str:
    r = client.post("/api/novel/create", json={"title": title, "genre": "末世"})
    assert r.status_code == 200, r.text
    return str(r.json()["data"]["id"])


def _chapters(client: TestClient, novel_id: str):
    r = client.get(f"/api/novel/{novel_id}/chapters")
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    return data["chapters"] if isinstance(data, dict) else data


# ── 1. 空模板章重号 ──────────────────────────────────────────────

def test_explicit_chapter1_reuses_empty_template():
    client = _client()
    nid = _create_novel(client, "线C重号显式")
    before = _chapters(client, nid)
    assert len(before) == 1 and before[0]["chapter_number"] == 1

    r = client.post(
        f"/api/novel/{nid}/chapters",
        json={"title": "第1章 残骸堆里的词条", "content": EXISTING, "chapter_number": 1},
    )
    assert r.status_code == 200, r.text
    after = _chapters(client, nid)
    assert len(after) == 1, f"空模板章与自建第1章重号污染: {after}"
    assert after[0]["chapter_number"] == 1
    assert after[0]["word_count"] > 0


def test_auto_chapter_number_reuses_sole_empty_template():
    client = _client()
    nid = _create_novel(client, "线C重号自动")
    r = client.post(
        f"/api/novel/{nid}/chapters",
        json={"title": "残骸堆里的词条", "content": EXISTING},
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["chapter_number"] == 1, "真第1章被空模板挤成第2章"
    assert len(_chapters(client, nid)) == 1


def test_next_chapter_after_filled_first_is_two():
    client = _client()
    nid = _create_novel(client, "线C正常第二章")
    client.post(f"/api/novel/{nid}/chapters",
                json={"title": "第一章", "content": EXISTING, "chapter_number": 1})
    r = client.post(f"/api/novel/{nid}/chapters",
                    json={"title": "第二章", "content": PAYOFF})
    assert r.json()["data"]["chapter_number"] == 2
    nums = [c["chapter_number"] for c in _chapters(client, nid)]
    assert nums == [1, 2]


def test_insert_at_existing_number_shifts_not_duplicates():
    client = _client()
    nid = _create_novel(client, "线C插入不重号")
    client.post(f"/api/novel/{nid}/chapters",
                json={"title": "甲", "content": EXISTING, "chapter_number": 1})
    client.post(f"/api/novel/{nid}/chapters",
                json={"title": "乙", "content": PAYOFF, "chapter_number": 2})
    # 在第1章后插入（前端 order=2 与既有第2章碰撞）不得重号
    r = client.post(f"/api/novel/{nid}/chapters",
                    json={"title": "插入章", "content": "新插入的正文内容，足够长。", "chapter_number": 2})
    assert r.status_code == 200, r.text
    nums = sorted(c["chapter_number"] for c in _chapters(client, nid))
    assert nums == [1, 2, 3], f"插入后编号重号/断号: {nums}"


# ── 2+4. 模型名真回显 + 续写爽点质检明示 ─────────────────────────

def _continue_with_mock(generated: str):
    client = _client()
    # 解析器把请求默认 qwen2.5:7b 解析到配置里的 agnes —— 返回必须报实际模型
    with patch(
        "app.api.ai.validate_and_resolve_model",
        return_value=("agnes", "agnes-3.0-flash", "k", "http://x", "cfg1"),
    ), patch(
        "app.api.ai.call_llm", new=AsyncMock(return_value=generated)
    ), patch(
        "app.api.ai._prepare_ai_context", return_value=EXISTING
    ):
        r = client.post("/api/ai/continue", json={"context": EXISTING, "length": 800})
    assert r.status_code == 200, r.text
    return r.json()["data"]


def test_continue_reports_actual_resolved_model():
    data = _continue_with_mock(PAYOFF)
    assert data["model"] == "agnes-3.0-flash", f"模型名假回显: {data.get('model')}"
    assert data.get("provider") == "agnes"


def test_continue_flags_pressure_dissolved_and_fabricated_prior():
    data = _continue_with_mock(DISSOLVED)
    quality = data.get("quality") or {}
    codes = [i["code"] for i in quality.get("issues", [])]
    assert quality.get("passed") is False, f"爽点消解未被质检明示: {data}"
    assert "pressure_dissolved_free" in codes, codes
    assert "fabricated_prior" in codes, codes


def test_continue_payoff_passes_quality():
    data = _continue_with_mock(PAYOFF)
    quality = data.get("quality") or {}
    assert quality.get("passed") is True, quality


def test_continuation_quality_unit():
    from app.core.continuation_quality import check_continuation_quality

    bad = check_continuation_quality(EXISTING, DISSOLVED)
    codes = [i["code"] for i in bad["issues"]]
    assert "pressure_dissolved_free" in codes
    assert "no_payoff" in codes
    assert "fabricated_prior" in codes
    assert bad["passed"] is False

    good = check_continuation_quality(EXISTING, PAYOFF)
    assert good["passed"] is True, good

    # 前文无压力/羞辱设定时，普通日常续写不误报
    calm = check_continuation_quality(
        "清晨的集市很热闹，他买了一碗豆浆，坐在摊边慢慢喝。",
        "喝完豆浆，他起身往城外走，路边的野花开得正好。他想起昨天答应妹妹的事，"
        "加快了脚步。走到桥头时，卖花的小姑娘塞给他一朵栀子花，不要钱，他笑着道了谢。",
    )
    assert calm["passed"] is True, calm


def test_narrative_engine_defects_include_continuation_quality():
    from app.core.narrative_engine import NarrativeEngine

    engine = NarrativeEngine(existing_text=EXISTING, chapter_type="开篇章", target=800)
    engine.feed(DISSOLVED)
    engine.finish()
    audit = engine.audit_sync()
    assert audit.get("continuation_quality", {}).get("passed") is False, audit
    codes = [d[0] for d in engine.defects(audit)]
    assert any(c in codes for c in ("pressure_dissolved_free", "fabricated_prior")), codes

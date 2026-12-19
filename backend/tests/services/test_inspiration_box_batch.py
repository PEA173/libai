# -*- coding: utf-8 -*-
"""灵感暂存箱整批（批0-3）后端回归：restore/沉淀/用途多值/幂等收藏/list 下推分页/大纲校验。

口径（2026-12-19 用户整批批准）：
- 沉淀保留：手动沉淀 + 超 30 天未用自动沉淀，可唤醒，沉淀不进静默召回；
- 已使用 = 加入孵化/进融合/魔改/加入大纲都算，用途多值去向记录；
- 全部页签维持排除已抑制（页头注明），list 返回 tab/source 计数；
- 融合结果可回流灵感箱（source_type=fusion_result 真生产方）。
"""
import asyncio
import json
import sqlite3

import pytest

from app.services import inspiration_box_service as svc


@pytest.fixture()
def box(tmp_path, monkeypatch):
    db_path = tmp_path / "app.db"
    monkeypatch.setattr(svc, "DATABASE_PATH", db_path)
    if hasattr(svc, "_SCHEMA_READY_FOR"):
        monkeypatch.setattr(svc, "_SCHEMA_READY_FOR", None)
    # 大纲目标作品校验要查 novels；outlines 表供 convert 写入
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE novels (id TEXT PRIMARY KEY, title TEXT, genre TEXT, description TEXT)")
    conn.execute(
        "CREATE TABLE outlines (id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT, "
        "title TEXT, content TEXT, chapter_range TEXT DEFAULT '')"
    )
    conn.execute("INSERT INTO novels(id, title) VALUES ('novel-1', '我的新书')")
    conn.commit()
    conn.close()
    return db_path


def run(coro):
    return asyncio.run(coro)


def make(title="退婚流开局", **kw):
    kw.setdefault("run_interpret", False)
    return run(svc.create_inspiration(title, **kw))


def raw_update(db_path, sql, args=()):
    conn = sqlite3.connect(db_path)
    conn.execute(sql, args)
    conn.commit()
    conn.close()


# ---------- P0-2 恢复推荐真恢复 ----------

def test_feedback_restore_brings_back_suppressed(box):
    oid = make()["id"]
    run(svc.add_feedback(oid, "suppress"))
    assert run(svc.list_inspirations())["total"] == 0
    assert run(svc.list_inspirations(status="suppressed"))["total"] == 1
    run(svc.add_feedback(oid, "restore"))
    data = run(svc.list_inspirations())
    assert [i["id"] for i in data["items"]] == [oid]
    assert data["items"][0]["status"] == "active"


def test_suppress_allowed_from_converted_and_dormant(box):
    oid = make()["id"]
    run(svc.add_feedback(oid, "use", {"usage": "outline"}))
    assert run(svc.get_inspiration(oid))["status"] == "converted"
    run(svc.add_feedback(oid, "suppress"))
    assert run(svc.get_inspiration(oid))["status"] == "suppressed"


# ---------- 沉淀规则 ----------

def test_manual_dormant_and_wake(box):
    oid = make()["id"]
    run(svc.add_feedback(oid, "dormant"))
    assert run(svc.get_inspiration(oid))["status"] == "dormant"
    assert run(svc.list_inspirations(status="dormant"))["total"] == 1
    # 沉淀仍在「全部」（只排除已抑制）
    assert run(svc.list_inspirations())["total"] == 1
    run(svc.add_feedback(oid, "restore"))
    assert run(svc.get_inspiration(oid))["status"] == "active"


def test_auto_dormant_after_30d_unused_but_not_used(box):
    old = make("旧灵感")["id"]
    used_old = make("旧但用过")["id"]
    run(svc.add_feedback(used_old, "use", {"usage": "fusion"}))
    raw_update(box, "UPDATE inspiration_objects SET created_at = datetime('now','-40 days'), "
                    "last_retrieved_at = NULL")
    data = run(svc.list_inspirations(status="dormant"))
    assert [i["id"] for i in data["items"]] == [old]


def test_dormant_excluded_from_recommend_candidates_but_searchable(box):
    oid = make("古剑成长线", user_note="古剑")["id"]
    run(svc.add_feedback(oid, "dormant"))
    cands = run(svc._collect_candidates("古剑"))
    assert oid not in {c["id"] for c in cands}
    found = run(svc.search_inspirations("古剑"))
    assert oid in {i["id"] for i in found["items"]}
    assert found["items"][0]["status"] == "dormant"


# ---------- 用途多值去向 ----------

def test_usage_multi_value_writeback(box):
    oid = make(usage="fusion")["id"]
    item = run(svc.list_inspirations())["items"][0]
    assert item["usages"] == ["fusion"]
    run(svc.add_feedback(oid, "use", {"usage": "incubate", "incubation_project_id": "proj-9"}))
    run(svc.add_feedback(oid, "use", {"usage": "transform"}))
    item = run(svc.list_inspirations())["items"][0]
    assert set(item["usages"]) == {"fusion", "incubate", "transform"}
    assert item["incubation_project_id"] == "proj-9"
    # 用途筛选下推后端
    assert run(svc.list_inspirations(usage="incubate"))["total"] == 1
    assert run(svc.list_inspirations(usage="outline"))["total"] == 0
    assert run(svc.list_inspirations(usage="pending"))["total"] == 0
    assert run(svc.list_inspirations(used=True))["total"] == 1


def test_legacy_single_usage_row_still_filterable(box):
    oid = make()["id"]
    # 模拟存量：只有旧单值 usage 列，多值列为空
    raw_update(box, "UPDATE inspiration_objects SET usage='fusion', usages='' WHERE id=?", (oid,))
    item = run(svc.list_inspirations(usage="fusion"))["items"][0]
    assert item["usages"] == ["fusion"]
    # 回写新去向不丢旧值
    run(svc.add_feedback(oid, "use", {"usage": "incubate"}))
    item = run(svc.list_inspirations())["items"][0]
    assert set(item["usages"]) == {"fusion", "incubate"}


# ---------- 幂等收藏（扫榜查重去 localStorage） ----------

def test_create_idempotent_by_external_id(box):
    a = make("对标：《甲书》", source_type="ranking", external_id="fanqie:123")
    b = make("对标：《甲书》", source_type="ranking", external_id="fanqie:123")
    assert b["id"] == a["id"] and b.get("exists") is True
    c = make("对标：《甲书》", source_type="ranking", external_id="qidian:123")
    assert c["id"] != a["id"]
    assert run(svc.list_inspirations())["total"] == 2


def test_create_duplicate_title_hint_and_truncation_flag(box):
    make("同名灵感")
    again = make("同名灵感")
    assert again.get("duplicate_title") is True
    long = make("长" * 250)
    assert long.get("title_truncated") is True


# ---------- list 下推 / 分页 / 计数 / 证据摘要 ----------

def test_list_pagination_counts_and_evidence_excerpt(box):
    for i in range(5):
        make(f"灵感{i}", evidence=[{"raw_text": f"原文片段{i}古剑", "source_work_id": "某书", "chapter_id": "3"}])
    make("抑制条", )
    sup = run(svc.list_inspirations(keyword="抑制"))["items"][0]["id"]
    run(svc.add_feedback(sup, "suppress"))
    page1 = run(svc.list_inspirations(limit=2, offset=0))
    page2 = run(svc.list_inspirations(limit=2, offset=2))
    assert page1["total"] == 5 and len(page1["items"]) == 2 and len(page2["items"]) == 2
    assert {i["id"] for i in page1["items"]}.isdisjoint({i["id"] for i in page2["items"]})
    assert page1["counts"]["suppressed"] == 1
    assert page1["counts"]["all"] == 5
    assert page1["source_counts"]["manual"] == 5
    assert "原文片段" in page1["items"][0]["evidence_excerpt"]


def test_list_source_alias_reading_includes_legacy_imported_with_evidence(box):
    legacy = make("阅读旧收藏", source_type="imported_work",
                  evidence=[{"raw_text": "选文原文", "source_work_id": "某书"}])["id"]
    cart = make("对标：《乙书》", source_type="imported_work", usage="fusion")["id"]
    ent = make("实体卡", source_type="analysis_result")["id"]
    reading = run(svc.list_inspirations(source_type="reading"))
    assert legacy in {i["id"] for i in reading["items"]}
    assert cart not in {i["id"] for i in reading["items"]}
    ai_reader = run(svc.list_inspirations(source_type="ai_reader"))
    assert ent in {i["id"] for i in ai_reader["items"]}


# ---------- 加入大纲：校验作品 + 默认带最新魔改 ----------

def test_convert_validates_novel_and_uses_latest_transform(box):
    oid = make()["id"]
    with pytest.raises(ValueError):
        run(svc.convert_to_outline(oid, "不存在的作品"))
    conn = sqlite3.connect(box)
    conn.execute(
        "INSERT INTO inspiration_transformations(inspiration_id, transformed_content, status) VALUES (?,?, 'draft')",
        (oid, json.dumps({"mechanism": "身份反转", "plans": [{"title": "方案甲", "content": "转译内容甲"}]}, ensure_ascii=False)),
    )
    conn.commit(); conn.close()
    res = run(svc.convert_to_outline(oid, "novel-1"))
    conn = sqlite3.connect(box)
    content = conn.execute("SELECT content FROM outlines WHERE id=?", (res["outline_id"],)).fetchone()[0]
    conn.close()
    assert "转译内容甲" in content and "身份反转" in content
    item = run(svc.list_inspirations())["items"][0]
    assert "outline" in item["usages"] and item["status"] == "converted"


def test_convert_can_skip_transform(box):
    oid = make(user_note="只有备注")["id"]
    conn = sqlite3.connect(box)
    conn.execute(
        "INSERT INTO inspiration_transformations(inspiration_id, transformed_content, status) VALUES (?,?, 'draft')",
        (oid, json.dumps({"mechanism": "m", "plans": [{"title": "t", "content": "不应出现"}]}, ensure_ascii=False)),
    )
    conn.commit(); conn.close()
    res = run(svc.convert_to_outline(oid, "novel-1", use_transformation=False))
    conn = sqlite3.connect(box)
    content = conn.execute("SELECT content FROM outlines WHERE id=?", (res["outline_id"],)).fetchone()[0]
    conn.close()
    assert "不应出现" not in content and "只有备注" in content


# ---------- 编辑 / 批量反馈 / 融合回流 / 搜索降级 ----------

def test_update_inspiration_title_note(box):
    oid = make("旧标题")["id"]
    run(svc.update_inspiration(oid, title="新标题", user_note="新备注"))
    detail = run(svc.get_inspiration(oid))
    assert detail["title"] == "新标题" and detail["user_note"] == "新备注"
    with pytest.raises(ValueError):
        run(svc.update_inspiration(oid, title="  "))


def test_batch_feedback(box):
    a, b = make("甲")["id"], make("乙")["id"]
    res = run(svc.batch_feedback([a, b, "missing"], "suppress"))
    assert res["updated"] == 2 and res["not_found"] == ["missing"]
    assert run(svc.list_inspirations())["total"] == 0
    run(svc.batch_feedback([a, b], "restore"))
    assert run(svc.list_inspirations())["total"] == 2


def test_fusion_result_reflow_idempotent(box):
    a = run(svc.create_from_fusion(session_id="s1", title="融合结果：《方案》v1", content="融合产物正文"))
    b = run(svc.create_from_fusion(session_id="s1", title="融合结果：《方案》v1", content="融合产物正文"))
    assert a["id"] == b["id"] and b.get("exists") is True
    items = run(svc.list_inspirations(source_type="fusion_result"))["items"]
    assert len(items) == 1 and "融合产物正文" in items[0]["evidence_excerpt"]


def test_search_exact_keyword_skips_llm_and_respects_limit(box, monkeypatch):
    for i in range(8):
        make(f"古剑条目{i}", user_note="古剑")
    async def boom(*a, **k):
        raise AssertionError("精确命中不应走 LLM Rerank")
    monkeypatch.setattr(svc, "_rerank_with_llm", boom)
    found = run(svc.search_inspirations("古剑", limit=8))
    assert len(found["items"]) == 8
    assert found["items"][0]["source_type"] == "manual"


def test_not_relevant_undo_restores_weight(box):
    oid = make()["id"]
    run(svc.add_feedback(oid, "not_relevant"))
    assert run(svc.get_inspiration(oid))["feedback_weight"] == pytest.approx(0.5)
    run(svc.add_feedback(oid, "undo_not_relevant"))
    assert run(svc.get_inspiration(oid))["feedback_weight"] == pytest.approx(1.0)

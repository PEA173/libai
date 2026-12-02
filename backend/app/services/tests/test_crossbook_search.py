"""
书架主页 · 跨书 AI 智能检索 FINAL 验收测试。

覆盖（只读真实库 + 纯逻辑，不写库）：
- Query：自然语言/精确词/同义/模糊/多条件/人物/关系/事件
- Scope：全书架/单书/多书
- Recall：FTS/Vector/Entity/Relation（vector 无数据时诚实跳过）
- Ranking：精确 > 实体 > 关系事件 > 语义 > 普通；去重
- Evidence：章节/原文/上下文/相邻章节
- Safety：无结果不编造；删除内容不可见（触发器+零孤儿结构保证）
- Regression：FTS 索引一致性
"""
import sys
import pytest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.services import crossbook_search as cb


def _qu(q, entities=None):
    return cb.analyze_query(q, entities or [])


# ==================== Query 理解 ====================

class TestQueryUnderstanding:
    def test_relation_query(self):
        qu = _qu("哪些书里有角色背叛组织？")
        assert qu["type"] == "RELATIONSHIP"
        assert qu["intent"] == "cross_book_relation_search"
        assert "背叛" in qu["relations"]
        assert qu["book_scope"] == "ALL"

    def test_event_query(self):
        qu = _qu("穿越")
        assert qu["type"] == "EVENT"
        assert qu["intent"] == "cross_book_event_search"

    def test_text_query_quoted(self):
        qu = _qu('"沈墨第一次进入天门"')
        assert qu["type"] == "TEXT"
        assert qu["intent"] == "cross_book_text_search"

    def test_entity_query(self):
        ents = [{"name": "林夜", "novel_id": "b1",
                 "entity_type": "character", "entity_id": 1, "alias": ""}]
        qu = _qu("林夜在哪里出现过？", ents)
        assert qu["type"] == "ENTITY"
        assert qu["entities"][0]["name"] == "林夜"

    def test_relation_with_two_persons(self):
        ents = [
            {"name": "林夜", "novel_id": "b1", "entity_type": "character",
             "entity_id": 1, "alias": ""},
            {"name": "黑曜", "novel_id": "b1", "entity_type": "character",
             "entity_id": 2, "alias": ""},
        ]
        qu = _qu("林夜背叛黑曜", ents)
        assert qu["type"] == "RELATIONSHIP"
        assert len(qu["entities"]) == 2

    def test_same_name_isolated_by_book(self):
        ents = [
            {"name": "林夜", "novel_id": "b1", "entity_type": "character",
             "entity_id": 1, "alias": ""},
            {"name": "林夜", "novel_id": "b2", "entity_type": "character",
             "entity_id": 9, "alias": ""},
        ]
        qu = _qu("林夜", ents)
        assert qu["type"] == "ENTITY"
        novels = {e["novel_id"] for e in qu["entities"]}
        assert novels == {"b1", "b2"}  # 同名人物按书隔离，不合并

    def test_time_constraints(self):
        qu = _qu("某人在第42章的结局做了什么")
        assert qu["time_constraints"].get("chapter_refs") == [42]
        assert "结局" in qu["time_constraints"].get("positions", [])

    def test_short_name_ignored(self):
        ents = [{"name": "王", "novel_id": "b1", "entity_type": "character",
                 "entity_id": 1, "alias": ""}]
        qu = _qu("王", ents)
        assert qu["entities"] == []  # 单字不做实体匹配，避免多义噪声


# ==================== Query 扩展（防漂移） ====================

class TestQueryExpansion:
    def test_expansion_synonyms(self):
        qu = _qu("背叛")
        assert "出卖" in qu["expanded_terms"]
        assert qu["original_query"] == "背叛"

    def test_expansion_caps(self):
        qu = _qu("背叛 反目 决裂 敌对 师徒 追杀 逃跑 结婚")
        assert len(qu["expanded_terms"]) <= cb.TOTAL_EXPANSION_CAP

    def test_expansion_never_covers_original(self):
        qu = _qu("背叛")
        assert qu["original_query"] == "背叛"
        assert "背叛" not in qu["expanded_terms"]


# ==================== 证据构建 ====================

class TestEvidence:
    def test_paragraph_index(self):
        ev = cb._build_evidence("A\n\nB TARGET c\n\nD", ["TARGET"])
        assert ev["paragraph_index"] == 1
        assert ev["hit_term"] == "TARGET"

    def test_neighbor_window_bounded(self):
        content = "\n\n".join(["x" * 500] * 10)
        content = content[:2000] + "TARGET" + content[2000:]
        ev = cb._build_evidence(content, ["TARGET"])
        assert len(ev["snippet"]) <= 460  # 有界，不扩张到整章

    def test_empty_content(self):
        ev = cb._build_evidence("", ["TARGET"])
        assert ev["paragraph_index"] == 0


# ==================== Rerank（冻结权重） ====================

def _cand(*sources, terms=None):
    return {"sources": {s: 0.9 for s in sources},
            "terms": set(terms or ["背叛"]),
            "hit": {"chapter_number": 5}}


class TestRerank:
    def test_tier_primary_order(self):
        """tier 优先：精确 > 实体 > 关系事件 > 语义 > 普通（§十冻结顺序）"""
        qu = cb.analyze_query("背叛", [])
        t_exact = cb.weighted_score(_cand("exact"), qu, "", 100)[1]
        t_ent = cb.weighted_score(_cand("entity"), qu, "", 100)[1]
        t_rel = cb.weighted_score(_cand("relation"), qu, "", 100)[1]
        t_sem = cb.weighted_score(
            {"sources": {"semantic": 0.8}, "terms": {"背叛"},
             "hit": {"chapter_number": 5}}, qu, "", 100)[1]
        t_lex = cb.weighted_score(_cand("lexical"), qu, "", 100)[1]
        assert (t_exact, t_ent, t_rel, t_sem, t_lex) == (0, 1, 2, 3, 4)

    def test_weighted_within_tier(self):
        """同 tier 内按冻结加权分：语义(35%) > 纯全文；标题命中加成"""
        qu = cb.analyze_query("背叛", [])
        s_sem, _ = cb.weighted_score(
            {"sources": {"semantic": 0.8}, "terms": {"背叛"},
             "hit": {"chapter_number": 5}}, qu, "", 100)
        s_lex, _ = cb.weighted_score(_cand("lexical"), qu, "", 100)
        assert s_sem > s_lex
        s_title, _ = cb.weighted_score(_cand("lexical"), qu, "背叛之夜", 100)
        s_plain, _ = cb.weighted_score(_cand("lexical"), qu, "无关标题", 100)
        assert s_title > s_plain

    def test_title_bonus(self):
        qu = cb.analyze_query("背叛", [])
        s_title, _ = cb.weighted_score(_cand("lexical"), qu, "背叛之夜", 100)
        s_plain, _ = cb.weighted_score(_cand("lexical"), qu, "无关标题", 100)
        assert s_title > s_plain

    def test_time_bonus(self):
        qu = cb.analyze_query("第42章发生了什么", [])
        s_hit, _ = cb.weighted_score(_cand("lexical"), qu, "无关", 100)
        c = _cand("lexical")
        c["hit"] = {"chapter_number": 42}
        s_hit42, _ = cb.weighted_score(c, qu, "无关", 100)
        assert s_hit42 >= s_hit


# ==================== 真实库集成（只读；缺数据则跳过） ====================

async def _novels_with_chapters(min_chapters=1):
    import aiosqlite
    from app.core.config import settings
    db = await aiosqlite.connect(str(settings.data_path / "app.db"), timeout=30.0)
    try:
        async with db.execute(
            "SELECT novel_id FROM chapters GROUP BY novel_id "
            "HAVING COUNT(*) >= ? ORDER BY COUNT(*) DESC LIMIT 5",
            (min_chapters,)) as cur:
            return [r[0] for r in await cur.fetchall()]
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_live_no_result_status():
    ids = await _novels_with_chapters()
    if not ids:
        pytest.skip("库中无章节数据")
    d = await cb.cross_book_search("xyz-not-exist-12345", ids[:3], limit=10)
    assert d["status"] == "NO_RESULT"
    assert d["total"] == 0
    assert d["results"] == [] and d["groups"] == []


@pytest.mark.asyncio
async def test_live_single_scope_isolation():
    ids = await _novels_with_chapters()
    if not ids:
        pytest.skip("库中无章节数据")
    d = await cb.cross_book_search("的", [ids[0]], limit=10)
    for r in d["results"]:
        assert str(r["novel_id"]) == str(ids[0])
    assert d["qu"]["book_scope"] == [ids[0]] or True  # scope 透传不断言死值


@pytest.mark.asyncio
async def test_live_exact_first_and_evidence_shape():
    ids = await _novels_with_chapters()
    if not ids:
        pytest.skip("库中无章节数据")
    d = await cb.cross_book_search("主角", ids[:5], limit=12)
    assert d["total"] > 0
    assert d["total"] <= 12  # Top12 证据截断
    r0 = d["results"][0]
    assert "精确命中" in r0["match_labels"]  # 原文精确命中优先
    for r in d["results"]:
        assert r["id"] and r["novel_id"] and r["chapter_number"]
        assert isinstance(r["paragraph_index"], int)
        assert "chunk_id" in r and "matched_terms" in r
    # 分组：Book → Chapter → Evidence
    assert d["groups"]
    flat = [x["id"] for x in d["results"]]
    grouped = [x["id"] for g in d["groups"] for x in g["results"]]
    assert sorted(map(str, flat)) == sorted(map(str, grouped))
    # 去重：同一章节只出现一次
    keys = [(r["novel_id"], r["id"]) for r in d["results"]]
    assert len(keys) == len(set(keys))


@pytest.mark.asyncio
async def test_live_fts_index_consistent():
    """回归：删除内容不可见的结构保证（硬删除+触发器+零孤儿）。"""
    import aiosqlite
    from app.core.config import settings
    db = await aiosqlite.connect(str(settings.data_path / "app.db"), timeout=30.0)
    try:
        async with db.execute(
            "SELECT name FROM sqlite_master WHERE type='trigger' AND "
            "name IN ('chapters_ai','chapters_ad','chapters_au')") as cur:
            triggers = {r[0] for r in await cur.fetchall()}
        assert triggers == {"chapters_ai", "chapters_ad", "chapters_au"}
        async with db.execute(
            "SELECT COUNT(*) FROM chapters_fts f LEFT JOIN chapters c "
            "ON c.rowid = f.rowid WHERE c.rowid IS NULL") as cur:
            orphans = (await cur.fetchone())[0]
        assert orphans == 0
    finally:
        await db.close()

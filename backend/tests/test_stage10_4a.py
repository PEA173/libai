"""阶段 10-4a：人物与关系中心 — 后端数据层测试。

覆盖（冻结契约）：
- A1 关系阶段聚合：phase 映射 / 连续同 phase 合并 / 血亲锁定 / 恋人覆盖 /
   振荡修正 / at_chapter 真实改变 current_phase / 批量聚合禁 N+1
- A2 upsert_entity source_chapters 跨章累积（去重排序 + last_seen_chapter=max）
- A3 /creative/world/graph 字段增强（appearance_count/first_chapter/last_chapter/
   phase + 保留真实字段 + 证据批量计数无 per-link 查询）
- A4 阶段链查询与批量一致性
"""

import json
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import aiosqlite
import pytest
import pytest_asyncio


# ═══════════════════════════════════════════════════════════════
# fixture：临时 app.db（含阶段聚合所需全部表）
# ═══════════════════════════════════════════════════════════════

class _CountingDB:
    """包装 aiosqlite 连接，统计 execute 调用次数（N+1 验证）。

    close() 为 no-op：单例连接由测试生命周期管理，service 内部 finally 的
    close 若真正关闭连接，会打到后续断言正在使用的同一连接上。
    """

    def __init__(self, inner):
        self.inner = inner
        self.execute_count = 0

    async def execute(self, sql: str, parameters=None):
        self.execute_count += 1
        return await self.inner.execute(sql, parameters)

    async def close(self):
        return None

    async def really_close(self):
        return await self.inner.close()

    def __getattr__(self, name):
        return getattr(self.inner, name)


@pytest_asyncio.fixture
async def tmp_db(monkeypatch):
    """创建临时 app.db（含全部所需表），patch 各 service 的 get_standalone_db。

    单例连接：测试内与 service 内部拿到同一 _CountingDB，execute_count 全局连续，
    N+1 计数断言才能成立。teardown 时真正关闭连接（service 内部的 close 为 no-op）。
    """
    _tmp_base = Path(__file__).resolve().parent / ".pytest_tmp"
    _tmp_base.mkdir(parents=True, exist_ok=True)
    db_path = Path(tempfile.mkdtemp(dir=str(_tmp_base))) / "test_app.db"

    async def _make_db():
        db = await aiosqlite.connect(str(db_path), isolation_level=None)
        db.row_factory = aiosqlite.Row
        await db.execute("PRAGMA journal_mode=WAL;")
        await db.execute("PRAGMA synchronous=NORMAL;")
        await db.execute("""CREATE TABLE IF NOT EXISTS novels (
            id TEXT PRIMARY KEY, title TEXT DEFAULT ''
        )""")
        await db.execute("""CREATE TABLE IF NOT EXISTS world_entities (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            entity_type TEXT NOT NULL DEFAULT 'concept',
            name TEXT NOT NULL,
            canonical_name TEXT DEFAULT '',
            aliases TEXT DEFAULT '[]',
            summary TEXT DEFAULT '',
            description TEXT DEFAULT '',
            properties TEXT DEFAULT '{}',
            image_url TEXT DEFAULT '',
            map_layer_id INTEGER,
            map_x REAL,
            map_y REAL,
            importance INTEGER DEFAULT 3,
            entity_status TEXT DEFAULT 'active',
            source_chapters TEXT DEFAULT '[]',
            auto_extracted BOOLEAN DEFAULT 1,
            user_confirmed BOOLEAN DEFAULT 0,
            last_seen_chapter INTEGER,
            locked_by_user INTEGER DEFAULT 0,
            confidence REAL DEFAULT 1.0,
            provenance TEXT DEFAULT 'manual',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )""")
        await db.execute("""CREATE TABLE IF NOT EXISTS world_relationships (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            source_id INTEGER NOT NULL,
            target_id INTEGER NOT NULL,
            relation_type TEXT DEFAULT 'related',
            predicate TEXT DEFAULT 'related_to',
            label TEXT DEFAULT '',
            weight REAL DEFAULT 1.0,
            polarity TEXT DEFAULT 'neutral',
            description TEXT DEFAULT '',
            status TEXT DEFAULT 'active',
            valid_from_chapter INTEGER,
            valid_to_chapter INTEGER,
            user_confirmed INTEGER DEFAULT 0,
            provenance TEXT DEFAULT 'manual',
            confidence REAL DEFAULT 1.0,
            auto_extracted INTEGER DEFAULT 0,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )""")
        await db.execute("""CREATE TABLE IF NOT EXISTS world_relation_evidence (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            relationship_id INTEGER NOT NULL,
            chapter_id INTEGER,
            chapter_no INTEGER,
            quote TEXT NOT NULL DEFAULT '',
            paragraph_index INTEGER,
            char_start INTEGER,
            char_end INTEGER,
            extraction_note TEXT DEFAULT '',
            confidence REAL DEFAULT 1.0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )""")
        await db.execute("""CREATE TABLE IF NOT EXISTS world_entity_positions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            entity_id INTEGER NOT NULL,
            view_type TEXT NOT NULL,
            x REAL,
            y REAL,
            z REAL,
            pinned INTEGER DEFAULT 0
        )""")
        return _CountingDB(db)

    _singleton: Dict[str, Any] = {}

    async def _fake_get_standalone_db(name: str = "app"):
        if "db" not in _singleton:
            _singleton["db"] = await _make_db()
        return _singleton["db"]

    monkeypatch.setattr("app.services.world_engine.get_standalone_db", _fake_get_standalone_db)
    monkeypatch.setattr("app.services.relation_stage_service.get_standalone_db", _fake_get_standalone_db)
    yield _fake_get_standalone_db
    if "db" in _singleton:
        await _singleton["db"].really_close()


# ═══════════════════════════════════════════════════════════════
# 数据种子 helpers
# ═══════════════════════════════════════════════════════════════

async def _insert_entity(db, novel_id: str, eid: int, name: str, source_chapters=None):
    await db.execute(
        """INSERT INTO world_entities
           (id, novel_id, entity_type, name, canonical_name, source_chapters, last_seen_chapter)
           VALUES (?, ?, 'character', ?, ?, ?, ?)""",
        (eid, novel_id, name, name,
         json.dumps(source_chapters or [], ensure_ascii=False),
         max(source_chapters) if source_chapters else None),
    )


async def _insert_rel(
    db,
    novel_id: str,
    rel_id: int,
    source_id: int,
    target_id: int,
    predicate: str = "related_to",
    polarity: str = "neutral",
    valid_from: Optional[int] = None,
    valid_to: Optional[int] = None,
    status: str = "active",
):
    await db.execute(
        """INSERT INTO world_relationships
           (id, novel_id, source_id, target_id, relation_type, predicate, polarity,
            status, valid_from_chapter, valid_to_chapter)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (rel_id, novel_id, source_id, target_id, predicate, predicate, polarity,
         status, valid_from, valid_to),
    )


async def _insert_evidence(db, rel_id: int, chapters: List[int]):
    for ch in chapters:
        await db.execute(
            """INSERT INTO world_relation_evidence
               (relationship_id, chapter_no, quote)
               VALUES (?, ?, ?)""",
            (rel_id, ch, f"证据-章{ch}"),
        )


def _rel(id: int, predicate: str, polarity: str = "neutral",
         valid_from: Optional[int] = None, valid_to: Optional[int] = None) -> Dict:
    return {
        "id": id, "source_id": 1, "target_id": 2,
        "predicate": predicate, "polarity": polarity,
        "valid_from_chapter": valid_from, "valid_to_chapter": valid_to,
    }


# ═══════════════════════════════════════════════════════════════
# A1：phase 映射（纯函数）
# ═══════════════════════════════════════════════════════════════

class TestPhaseMapping:
    """_phase_for_predicate 映射规则。"""

    def test_enemy_english(self):
        from app.services.relation_stage_service import _phase_for_predicate
        assert _phase_for_predicate("enemy_of", "negative") == "enemy"
        assert _phase_for_predicate("killed_by", "negative") == "enemy"

    def test_enemy_chinese(self):
        from app.services.relation_stage_service import _phase_for_predicate
        assert _phase_for_predicate("敌对", "neutral") == "enemy"
        assert _phase_for_predicate("仇人", "negative") == "enemy"

    def test_negative_polarity_overrides(self):
        """polarity=negative 强改敌，即使谓词是中性的。"""
        from app.services.relation_stage_service import _phase_for_predicate
        assert _phase_for_predicate("related_to", "negative") == "enemy"

    def test_ally_english(self):
        from app.services.relation_stage_service import _phase_for_predicate
        assert _phase_for_predicate("ally_of", "positive") == "ally"
        assert _phase_for_predicate("spouse_of", "positive") == "ally"
        assert _phase_for_predicate("leader_of", "positive") == "ally"

    def test_ally_family_intimate_hierarchical(self):
        from app.services.relation_stage_service import _phase_for_predicate
        assert _phase_for_predicate("父子", "neutral") == "ally"
        assert _phase_for_predicate("恋人", "positive") == "ally"
        assert _phase_for_predicate("夫妻", "positive") == "ally"
        assert _phase_for_predicate("师徒", "neutral") == "ally"

    def test_friend(self):
        from app.services.relation_stage_service import _phase_for_predicate
        assert _phase_for_predicate("friend_of", "positive") == "friend"
        assert _phase_for_predicate("朋友", "positive") == "friend"
        assert _phase_for_predicate("同门", "neutral") == "friend"
        assert _phase_for_predicate("盟友", "positive") == "friend"

    def test_stranger_weak(self):
        from app.services.relation_stage_service import _phase_for_predicate
        assert _phase_for_predicate("related_to", "neutral") == "stranger"
        assert _phase_for_predicate("member_of", "neutral") == "stranger"
        assert _phase_for_predicate("", "neutral") == "stranger"


# ═══════════════════════════════════════════════════════════════
# A1：阶段链聚合（纯函数）
# ═══════════════════════════════════════════════════════════════

class TestBuildStageChain:
    """build_stage_chain 聚合规则。"""

    def test_empty(self):
        from app.services.relation_stage_service import build_stage_chain, current_phase
        stages = build_stage_chain([], {})
        assert stages == []
        assert current_phase(stages) is None

    def test_single_relation(self):
        from app.services.relation_stage_service import build_stage_chain
        stages = build_stage_chain([_rel(1, "敌对", "negative", 5)], {1: [5]})
        assert len(stages) == 1
        assert stages[0]["phase"] == "enemy"
        assert stages[0]["from_chapter"] == 5
        assert stages[0]["evidence_count"] == 1
        assert stages[0]["relation_ids"] == [1]
        assert stages[0]["relation_types"] == ["敌对"]

    def test_merge_consecutive_same_phase(self):
        """连续同 phase 的两行必须合并为一个 stage。"""
        from app.services.relation_stage_service import build_stage_chain
        stages = build_stage_chain(
            [_rel(1, "朋友", "positive", 1), _rel(2, "好友", "positive", 5)],
            {1: [1], 2: [5]},
        )
        assert len(stages) == 1
        assert stages[0]["phase"] == "friend"
        assert stages[0]["from_chapter"] == 1
        assert stages[0]["relation_ids"] == [1, 2]
        assert stages[0]["evidence_count"] == 2

    def test_phase_evolution_keeps_clean_chain(self):
        """干净演变（无回访）保留多阶段：陌生→朋友→敌对。"""
        from app.services.relation_stage_service import build_stage_chain, current_phase
        stages = build_stage_chain(
            [_rel(1, "related_to", "neutral", 1), _rel(2, "朋友", "positive", 5),
             _rel(3, "敌对", "negative", 10)],
            {1: [1], 2: [5], 3: [10]},
        )
        assert [s["phase"] for s in stages] == ["stranger", "friend", "enemy"]
        assert stages[0]["from_chapter"] == 1
        assert stages[1]["from_chapter"] == 5
        assert stages[2]["from_chapter"] == 10
        assert current_phase(stages) == "enemy"

    def test_oscillation_correction(self):
        """回访（A...A）判定为振荡：敌对→朋友→敌对 合并为最高频单阶段 enemy。"""
        from app.services.relation_stage_service import build_stage_chain, current_phase
        stages = build_stage_chain(
            [_rel(1, "敌对", "negative", 1), _rel(2, "朋友", "positive", 3),
             _rel(3, "敌对", "negative", 5)],
            {1: [1], 2: [3], 3: [5]},
        )
        assert len(stages) == 1
        assert stages[0]["phase"] == "enemy"
        assert stages[0]["from_chapter"] == 1
        assert current_phase(stages) == "enemy"

    def test_blood_lock_ignores_weak_enemy(self):
        """血亲锁定：family 关系证据 >=3 章锁定 ally，后续敌对证据 <3 章被忽略。"""
        from app.services.relation_stage_service import build_stage_chain, current_phase
        stages = build_stage_chain(
            [_rel(1, "父女", "neutral", 1), _rel(2, "敌对", "negative", 10)],
            {1: [1, 2, 3], 2: [10]},
        )
        assert len(stages) == 1
        assert stages[0]["phase"] == "ally"
        assert current_phase(stages) == "ally"

    def test_blood_lock_requires_three_chapters(self):
        """family 证据 <3 章不锁定：父女 2 章 + 敌对 → 保留两个阶段。"""
        from app.services.relation_stage_service import build_stage_chain
        stages = build_stage_chain(
            [_rel(1, "父女", "neutral", 1), _rel(2, "敌对", "negative", 10)],
            {1: [1, 2], 2: [10]},
        )
        assert [s["phase"] for s in stages] == ["ally", "enemy"]

    def test_lover_lock_overrides_weak_hostile(self):
        """恋人覆盖：intimate 类（恋人）证据 >=3 章同样触发锁定，弱敌对被忽略。"""
        from app.services.relation_stage_service import build_stage_chain, current_phase
        stages = build_stage_chain(
            [_rel(1, "恋人", "positive", 1), _rel(2, "情敌", "negative", 9)],
            {1: [1, 2, 3], 2: [9]},
        )
        assert len(stages) == 1
        assert stages[0]["phase"] == "ally"
        assert current_phase(stages) == "ally"

    def test_strong_enemy_not_ignored_by_lock(self):
        """锁定后敌对证据 >=3 章仍保留（冲突以最新为准，不得吞掉强敌对）。"""
        from app.services.relation_stage_service import build_stage_chain, current_phase
        stages = build_stage_chain(
            [_rel(1, "父女", "neutral", 1), _rel(2, "敌对", "negative", 10)],
            {1: [1, 2, 3], 2: [10, 11, 12]},
        )
        assert [s["phase"] for s in stages] == ["ally", "enemy"]
        assert current_phase(stages) == "enemy"

    def test_evidence_count_dedup_chapters(self):
        """证据章号去重后计数。"""
        from app.services.relation_stage_service import build_stage_chain
        stages = build_stage_chain([_rel(1, "朋友", "positive", 5)], {1: [5, 5, 7]})
        assert stages[0]["evidence_count"] == 2


# ═══════════════════════════════════════════════════════════════
# A1：at_chapter 过滤（纯函数）
# ═══════════════════════════════════════════════════════════════

class TestAtChapterFilter:
    """at_chapter 必须真实改变 current_phase。"""

    def test_not_started_relations_excluded(self):
        from app.services.relation_stage_service import _filter_at_chapter
        rels = [_rel(1, "敌对", "negative", 5)]
        assert _filter_at_chapter(rels, 3) == []
        assert _filter_at_chapter(rels, 5) == rels

    def test_ended_relations_excluded(self):
        from app.services.relation_stage_service import _filter_at_chapter
        rels = [_rel(1, "敌对", "negative", 1, 3)]
        assert _filter_at_chapter(rels, 2) == rels
        assert _filter_at_chapter(rels, 4) == []

    def test_no_at_chapter_keeps_all(self):
        from app.services.relation_stage_service import _filter_at_chapter
        rels = [_rel(1, "敌对", "negative", 1, 3), _rel(2, "朋友", "positive", 5)]
        assert _filter_at_chapter(rels, None) == rels


# ═══════════════════════════════════════════════════════════════
# A1/A4：DB 版阶段链（get_relation_stages）
# ═══════════════════════════════════════════════════════════════

class TestRelationStagesDb:
    """get_relation_stages：阶段链 + at_chapter 真实影响 current_phase。"""

    pytestmark = pytest.mark.asyncio

    async def test_three_phases(self, tmp_db):
        from app.services.relation_stage_service import get_relation_stages
        db = await tmp_db()
        try:
            await _insert_entity(db, "n1", 1, "萧炎", [1, 5, 10])
            await _insert_entity(db, "n1", 2, "药老", [1, 5, 10])
            await _insert_rel(db, "n1", 1, 1, 2, "related_to", "neutral", 1)
            await _insert_rel(db, "n1", 2, 1, 2, "朋友", "positive", 5)
            await _insert_rel(db, "n1", 3, 1, 2, "敌对", "negative", 10)
            await _insert_evidence(db, 1, [1])
            await _insert_evidence(db, 2, [5])
            await _insert_evidence(db, 3, [10])
            result = await get_relation_stages("n1", 1, 2)
            assert [s["phase"] for s in result["stages"]] == ["stranger", "friend", "enemy"]
            assert result["current_phase"] == "enemy"
        finally:
            await db.close()

    async def test_at_chapter_changes_current_phase(self, tmp_db):
        """at_chapter 必须真实改变 current_phase：8→friend，1→stranger，无→enemy。"""
        from app.services.relation_stage_service import get_relation_stages
        db = await tmp_db()
        try:
            await _insert_entity(db, "n1", 1, "萧炎")
            await _insert_entity(db, "n1", 2, "药老")
            await _insert_rel(db, "n1", 1, 1, 2, "related_to", "neutral", 1)
            await _insert_rel(db, "n1", 2, 1, 2, "朋友", "positive", 5)
            await _insert_rel(db, "n1", 3, 1, 2, "敌对", "negative", 10)
            await _insert_evidence(db, 1, [1])
            await _insert_evidence(db, 2, [5])
            await _insert_evidence(db, 3, [10])
            assert (await get_relation_stages("n1", 1, 2, at_chapter=8))["current_phase"] == "friend"
            assert (await get_relation_stages("n1", 1, 2, at_chapter=1))["current_phase"] == "stranger"
            assert (await get_relation_stages("n1", 1, 2, at_chapter=10))["current_phase"] == "enemy"
            assert (await get_relation_stages("n1", 1, 2))["current_phase"] == "enemy"
        finally:
            await db.close()

    async def test_valid_to_ends_relation(self, tmp_db):
        """valid_to 结束的关系在 at_chapter 之后排除。"""
        from app.services.relation_stage_service import get_relation_stages
        db = await tmp_db()
        try:
            await _insert_entity(db, "n1", 1, "萧炎")
            await _insert_entity(db, "n1", 2, "药老")
            await _insert_rel(db, "n1", 1, 1, 2, "敌对", "negative", 1, 3)
            await _insert_rel(db, "n1", 2, 1, 2, "朋友", "positive", 5)
            await _insert_evidence(db, 1, [1])
            await _insert_evidence(db, 2, [5])
            assert (await get_relation_stages("n1", 1, 2, at_chapter=2))["current_phase"] == "enemy"
            assert (await get_relation_stages("n1", 1, 2, at_chapter=6))["current_phase"] == "friend"
        finally:
            await db.close()

    async def test_no_relations(self, tmp_db):
        from app.services.relation_stage_service import get_relation_stages
        db = await tmp_db()
        try:
            result = await get_relation_stages("n1", 1, 2)
            assert result == {"stages": [], "current_phase": None}
        finally:
            await db.close()

    async def test_direction_agnostic(self, tmp_db):
        """(1,2) 与 (2,1) 查询结果一致（无序对语义）。"""
        from app.services.relation_stage_service import get_relation_stages
        db = await tmp_db()
        try:
            await _insert_entity(db, "n1", 1, "萧炎")
            await _insert_entity(db, "n1", 2, "药老")
            await _insert_rel(db, "n1", 1, 2, 1, "敌对", "negative", 1)  # 反向插入
            await _insert_evidence(db, 1, [1])
            r1 = await get_relation_stages("n1", 1, 2)
            r2 = await get_relation_stages("n1", 2, 1)
            assert r1 == r2
            assert r1["current_phase"] == "enemy"
        finally:
            await db.close()


# ═══════════════════════════════════════════════════════════════
# A1：批量 phase 计算（compute_phase_map）
# ═══════════════════════════════════════════════════════════════

class TestComputePhaseMap:
    """批量 phase：多对分组 + 与单对一致 + N+1 证明。"""

    pytestmark = pytest.mark.asyncio

    async def test_batch_groups_by_pair(self, tmp_db):
        from app.services.relation_stage_service import compute_phase_map
        db = await tmp_db()
        try:
            rels = [
                _rel(1, "敌对", "negative", 1),
                _rel(2, "朋友", "positive", 1),
                _rel(3, "父女", "neutral", 1),
            ]
            # 第 1/2 行同对 (1,2)，第 3 行改 target=3
            rels[1]["id"] = 2
            rels[2]["target_id"] = 3
            await _insert_evidence(db, 1, [1])
            await _insert_evidence(db, 2, [1])
            await _insert_evidence(db, 3, [1, 2, 3])
            phase_map = await compute_phase_map("n1", rels)
            # 敌对阵(1章) + 朋友(1章) 同章稳定排序 → 阶段链 [enemy, friend]
            # current_phase = 链末位 friend（而非首行 enemy）
            assert phase_map[(1, 2)] == "friend"
            assert phase_map[(1, 3)] == "ally"       # 父女 3 章证据 → 锁定 ally
        finally:
            await db.close()

    async def test_batch_matches_single(self, tmp_db):
        """批量结果与单对 get_relation_stages 一致。"""
        from app.services.relation_stage_service import compute_phase_map, get_relation_stages
        db = await tmp_db()
        try:
            await _insert_entity(db, "n1", 1, "萧炎")
            await _insert_entity(db, "n1", 2, "药老")
            await _insert_entity(db, "n1", 3, "萧薰儿")
            await _insert_rel(db, "n1", 1, 1, 2, "related_to", "neutral", 1)
            await _insert_rel(db, "n1", 2, 1, 2, "朋友", "positive", 5)
            await _insert_rel(db, "n1", 3, 1, 2, "敌对", "negative", 10)
            await _insert_rel(db, "n1", 4, 1, 3, "父女", "neutral", 1)
            await _insert_evidence(db, 1, [1])
            await _insert_evidence(db, 2, [5])
            await _insert_evidence(db, 3, [10])
            await _insert_evidence(db, 4, [1, 2, 3])
            rel_rows = [
                {"id": 1, "source_id": 1, "target_id": 2, "predicate": "related_to",
                 "polarity": "neutral", "valid_from_chapter": 1, "valid_to_chapter": None},
                {"id": 2, "source_id": 1, "target_id": 2, "predicate": "朋友",
                 "polarity": "positive", "valid_from_chapter": 5, "valid_to_chapter": None},
                {"id": 3, "source_id": 1, "target_id": 2, "predicate": "敌对",
                 "polarity": "negative", "valid_from_chapter": 10, "valid_to_chapter": None},
                {"id": 4, "source_id": 1, "target_id": 3, "predicate": "父女",
                 "polarity": "neutral", "valid_from_chapter": 1, "valid_to_chapter": None},
            ]
            phase_map = await compute_phase_map("n1", rel_rows)
            single = await get_relation_stages("n1", 1, 2)
            assert phase_map[(1, 2)] == single["current_phase"] == "enemy"
            assert phase_map[(1, 3)] == "ally"
        finally:
            await db.close()

    async def test_no_n_plus_one(self, tmp_db):
        """N+1 证明：无论关系数量，compute_phase_map 内只执行 1 次 SQL（证据 IN 查询）。"""
        from app.services.relation_stage_service import compute_phase_map
        db = await tmp_db()
        try:
            await _insert_entity(db, "n1", 1, "萧炎")
            for i in range(2, 12):  # 10 个对端
                await _insert_entity(db, "n1", i, f"人物{i}")
            rel_rows = []
            for i in range(2, 12):
                rel_rows.append({"id": i, "source_id": 1, "target_id": i,
                                 "predicate": "朋友", "polarity": "positive",
                                 "valid_from_chapter": 1, "valid_to_chapter": None})
                await _insert_rel(db, "n1", i, 1, i, "朋友", "positive", 1)
                await _insert_evidence(db, i, [1])
            before = db.execute_count
            phase_map = await compute_phase_map("n1", rel_rows)
            after = db.execute_count
            # 10 对关系，仅 1 次证据批量查询（IN），证明无逐关系查询
            assert after - before == 1
            assert len(phase_map) == 10
        finally:
            await db.close()

    async def test_evidence_map_skips_db(self, tmp_db):
        """调用方传入 evidence_map 时不再查询数据库（graph 端点复用连接）。"""
        from app.services.relation_stage_service import compute_phase_map
        db = await tmp_db()
        try:
            rel_rows = [_rel(1, "敌对", "negative", 1)]
            before = db.execute_count
            phase_map = await compute_phase_map(
                "n1", rel_rows, evidence_map={1: [1]},
            )
            after = db.execute_count
            assert after - before == 0
            assert phase_map[(1, 2)] == "enemy"
        finally:
            await db.close()


# ═══════════════════════════════════════════════════════════════
# A3：/creative/world/graph 字段增强（get_world_graph）
# ═══════════════════════════════════════════════════════════════

class TestWorldGraphEnhancement:
    """graph 端点真实字段：节点溯源三字段 + 边 phase/关系字段 + 无 per-link 查询。"""

    pytestmark = pytest.mark.asyncio

    async def _seed(self, db):
        await _insert_entity(db, "n1", 1, "萧炎", [1, 3, 7])
        await _insert_entity(db, "n1", 2, "药老", [1, 7])
        await _insert_entity(db, "n1", 3, "萧薰儿", [2, 5])
        await _insert_rel(db, "n1", 1, 1, 2, "related_to", "neutral", 1)
        await _insert_rel(db, "n1", 2, 1, 2, "朋友", "positive", 5)
        await _insert_rel(db, "n1", 3, 1, 2, "敌对", "negative", 10)
        await _insert_rel(db, "n1", 4, 1, 3, "父女", "neutral", 2)
        await _insert_evidence(db, 1, [1])
        await _insert_evidence(db, 2, [5])
        await _insert_evidence(db, 3, [10])
        await _insert_evidence(db, 4, [2, 3, 4])
        return db

    async def test_node_trace_fields(self, tmp_db):
        from app.services.world_engine import get_world_graph
        db = await tmp_db()
        try:
            await _insert_entity(db, "n1", 1, "萧炎", [1, 3, 7])
            await _insert_entity(db, "n1", 2, "药老", [1, 7])
            data = await get_world_graph("n1")
            node = next(n for n in data["nodes"] if n["name"] == "萧炎")
            assert node["appearance_count"] == 3
            assert node["first_chapter"] == 1
            assert node["last_chapter"] == 7
            node2 = next(n for n in data["nodes"] if n["name"] == "药老")
            assert node2["appearance_count"] == 2
            assert node2["first_chapter"] == 1
            assert node2["last_chapter"] == 7
        finally:
            await db.close()

    async def test_link_rich_fields(self, tmp_db):
        from app.services.world_engine import get_world_graph
        db = await tmp_db()
        try:
            await _insert_entity(db, "n1", 1, "萧炎")
            await _insert_entity(db, "n1", 2, "药老")
            await _insert_rel(db, "n1", 1, 1, 2, "朋友", "positive", 5)
            await _insert_evidence(db, 1, [5, 7])
            data = await get_world_graph("n1")
            assert len(data["links"]) == 1
            link = data["links"][0]
            assert link["relation_id"] == 1
            assert link["predicate"] == "朋友"
            assert link["polarity"] == "positive"
            assert link["confidence"] == 1.0
            assert link["status"] == "active"
            assert link["evidence_count"] == 2
            assert link["valid_from_chapter"] == 5
            assert link["category"] in ("family", "intimate", "social", "hostile", "hierarchical", "other")
            assert link["phase"] == "friend"
        finally:
            await db.close()

    async def test_link_phase_follows_at_chapter(self, tmp_db):
        """link.phase 随 at_chapter 变化：无 → enemy；at_chapter=8 → friend。"""
        from app.services.world_engine import get_world_graph
        db = await tmp_db()
        try:
            await self._seed(db)
            data_full = await get_world_graph("n1")
            link_full = next(l for l in data_full["links"] if l["source_id"] == 1 and l["target_id"] == 2)
            assert link_full["phase"] == "enemy"
            data_at8 = await get_world_graph("n1", at_chapter=8)
            link_at8 = next(l for l in data_at8["links"] if l["source_id"] == 1 and l["target_id"] == 2)
            assert link_at8["phase"] == "friend"
        finally:
            await db.close()

    async def test_batch_phase_matches_single(self, tmp_db):
        """graph link.phase 与 get_relation_stages 单对一致。"""
        from app.services.world_engine import get_world_graph
        from app.services.relation_stage_service import get_relation_stages
        db = await tmp_db()
        try:
            await self._seed(db)
            data = await get_world_graph("n1")
            for link in data["links"]:
                single = await get_relation_stages("n1", link["source_id"], link["target_id"])
                assert link["phase"] == single["current_phase"], (
                    f"pair ({link['source_id']},{link['target_id']}) 批量 phase 与单对不一致"
                )
        finally:
            await db.close()

    async def test_no_per_link_queries(self, tmp_db):
        """N+1 证明（graph 层）：link 数量翻倍不增加查询次数（证据批量 IN + 阶段纯内存）。

        固定节点数（position 查询数不变），仅翻倍每对的关系行数（4 links → 8 links）。
        """
        from app.services.world_engine import get_world_graph
        db = await tmp_db()
        try:
            await _insert_entity(db, "n1", 1, "萧炎")
            for i in range(2, 6):  # 4 个对端 → 4 对
                await _insert_entity(db, "n1", i, f"人物{i}")
            for i in range(2, 6):
                await _insert_rel(db, "n1", i, 1, i, "朋友", "positive", 1)
                await _insert_evidence(db, i, [1])
            before = db.execute_count
            data4 = await get_world_graph("n1")
            after4 = db.execute_count
            assert len(data4["links"]) == 4
            for i in range(2, 6):  # 每对再加 1 行 → 8 links（节点数不变）
                await _insert_rel(db, "n1", i + 10, 1, i, "好友", "positive", 2)
                await _insert_evidence(db, i + 10, [2])
            before10 = db.execute_count
            data8 = await get_world_graph("n1")
            after10 = db.execute_count
            assert len(data8["links"]) == 8
            # 4 links 与 8 links 的查询次数增量相等（无逐链接查询）
            assert after4 - before == after10 - before10
        finally:
            await db.close()


# ═══════════════════════════════════════════════════════════════
# A2：source_chapters 跨章累积（upsert_entity）
# ═══════════════════════════════════════════════════════════════

class TestSourceChaptersAccumulation:
    """upsert_entity：source_chapters 跨章累积（去重排序）+ last_seen_chapter=max。"""

    pytestmark = pytest.mark.asyncio

    async def test_accumulate_across_chapters(self, tmp_db):
        from app.services.world_engine import upsert_entity
        db = await tmp_db()
        try:
            await db.execute("INSERT INTO novels (id, title) VALUES ('n1', '测试')")
            eid = await upsert_entity("n1", "萧炎", "character", {
                "source_chapters": [1], "last_seen_chapter": 1,
            })
            await upsert_entity("n1", "萧炎", "character", {
                "source_chapters": [2], "last_seen_chapter": 2,
            })
            row = await (await db.execute(
                "SELECT source_chapters, last_seen_chapter FROM world_entities WHERE id=?",
                (eid,),
            )).fetchone()
            assert json.loads(row[0]) == [1, 2]
            assert row[1] == 2
        finally:
            await db.close()

    async def test_dedup_and_sort(self, tmp_db):
        from app.services.world_engine import upsert_entity
        db = await tmp_db()
        try:
            await db.execute("INSERT INTO novels (id, title) VALUES ('n1', '测试')")
            eid = await upsert_entity("n1", "萧炎", "character", {
                "source_chapters": [3, 1], "last_seen_chapter": 3,
            })
            await upsert_entity("n1", "萧炎", "character", {
                "source_chapters": [2, 1], "last_seen_chapter": 4,
            })
            row = await (await db.execute(
                "SELECT source_chapters, last_seen_chapter FROM world_entities WHERE id=?",
                (eid,),
            )).fetchone()
            assert json.loads(row[0]) == [1, 2, 3]
            assert row[1] == 4
        finally:
            await db.close()

    async def test_locked_entity_not_updated(self, tmp_db):
        from app.services.world_engine import upsert_entity
        db = await tmp_db()
        try:
            await db.execute("INSERT INTO novels (id, title) VALUES ('n1', '测试')")
            eid = await upsert_entity("n1", "萧炎", "character", {
                "source_chapters": [1], "last_seen_chapter": 1,
            })
            await db.execute(
                "UPDATE world_entities SET locked_by_user=1 WHERE id=?", (eid,),
            )
            await upsert_entity("n1", "萧炎", "character", {
                "source_chapters": [2], "last_seen_chapter": 2,
            })
            row = await (await db.execute(
                "SELECT source_chapters, last_seen_chapter FROM world_entities WHERE id=?",
                (eid,),
            )).fetchone()
            assert json.loads(row[0]) == [1]
            assert row[1] == 1
        finally:
            await db.close()

    async def test_insert_keeps_initial(self, tmp_db):
        from app.services.world_engine import upsert_entity
        db = await tmp_db()
        try:
            await db.execute("INSERT INTO novels (id, title) VALUES ('n1', '测试')")
            eid = await upsert_entity("n1", "萧炎", "character", {
                "source_chapters": [5, 6], "last_seen_chapter": 6,
            })
            row = await (await db.execute(
                "SELECT source_chapters, last_seen_chapter FROM world_entities WHERE id=?",
                (eid,),
            )).fetchone()
            assert json.loads(row[0]) == [5, 6]
            assert row[1] == 6
        finally:
            await db.close()

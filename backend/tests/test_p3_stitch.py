"""PHASE P3 回归测试: EntityPreScanner(#15) + FactValidator(#22) + 血缘锁定(#21) 缝合.

覆盖:
1. fact_validator: validate_entity / validate_relationship / validate_extraction
   (枚举校验 + 地理后缀 + 名称归一化 + 泛称过滤)
2. entity_pre_scanner: _scan_chapter / _aggregate_candidates / pre_scan_novel
   (entity_dictionary 幂等 upsert + load_dictionary_entities)
3. lineage_lock: resolve_relationship_types (血缘锁定 + 频次投票)
   + resolve_novel_relationship_conflicts (全书级 DB 消解)
4. SER 接入: world_fast_extractor / world_incremental_extractor 真实调用
   FactValidator + 预扫描词典并入 known_entities
"""

import asyncio
import sys
from pathlib import Path

import aiosqlite
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.fact_validator import (
    classify_location_tier,
    is_generic_name,
    is_likely_location,
    is_nickname_or_title,
    pick_canonical,
    validate_entity,
    validate_extraction,
    validate_relationship,
)
from app.services.lineage_lock import (
    LINEAGE_LOCK_MIN_CHAPTERS,
    resolve_relationship_types,
)
from app.services.entity_pre_scanner import (
    _aggregate_candidates,
    _scan_chapter,
)


# ═══════════════════════════════════════════════════════════════
# 1. FactValidator (#22)
# ═══════════════════════════════════════════════════════════════
class TestValidateEntity:
    def test_valid_character(self):
        ok, reason = validate_entity({"name": "孙悟空", "type": "character"})
        assert ok, reason

    def test_valid_location(self):
        ok, reason = validate_entity({"name": "青州城", "type": "location"})
        assert ok, reason

    def test_invalid_type(self):
        ok, reason = validate_entity({"name": "张三", "type": "dragon"})
        assert not ok
        assert "invalid_type" in reason

    def test_generic_name_rejected(self):
        ok, reason = validate_entity({"name": "众人", "type": "character"})
        assert not ok
        assert "generic_name" in reason

    def test_kinship_rejected(self):
        ok, reason = validate_entity({"name": "妈妈", "type": "character"})
        assert not ok

    def test_empty_name(self):
        ok, reason = validate_entity({"name": "", "type": "character"})
        assert not ok

    def test_not_dict(self):
        ok, reason = validate_entity("not a dict")
        assert not ok

    def test_character_with_location_suffix_corrected(self):
        # 末字为地点后缀的"角色"应被纠正为 location 语义
        ok, reason = validate_entity({"name": "锦城", "type": "character"})
        assert not ok
        assert "should_be_location" in reason

    def test_generic_location_rejected(self):
        ok, reason = validate_entity({"name": "天下", "type": "location"})
        assert not ok
        assert "generic_location" in reason


class TestValidateRelationship:
    def test_valid(self):
        ok, reason = validate_relationship({
            "source": "孙悟空", "target": "猪八戒",
            "predicate": "sibling_of", "polarity": "positive",
        })
        assert ok, reason

    def test_self_loop(self):
        ok, reason = validate_relationship({
            "source": "孙悟空", "target": "孙悟空",
            "predicate": "sibling_of",
        })
        assert not ok
        assert "self_loop" in reason

    def test_invalid_predicate(self):
        ok, reason = validate_relationship({
            "source": "孙悟空", "target": "猪八戒", "predicate": "时间旅行",
        })
        assert not ok
        assert "invalid_predicate" in reason

    def test_generic_endpoint(self):
        ok, reason = validate_relationship({
            "source": "众人", "target": "孙悟空", "predicate": "sibling_of",
        })
        assert not ok
        assert "generic_endpoint" in reason


class TestValidateExtraction:
    def test_batch_filter(self):
        entities = [
            {"name": "孙悟空", "type": "character"},
            {"name": "众人", "type": "character"},  # 泛称 → 拒绝
            {"name": "青州城", "type": "location"},
        ]
        rels = [
            {"source": "孙悟空", "target": "猪八戒", "predicate": "sibling_of"},
            {"source": "孙悟空", "target": "孙悟空", "predicate": "sibling_of"},  # 自环 → 拒绝
        ]
        valid_e, valid_r, stats = validate_extraction(entities, rels)
        assert len(valid_e) == 2
        assert len(valid_r) == 1
        assert stats["entity_rejected"] == 1
        assert stats["relation_rejected"] == 1


class TestFactValidatorHelpers:
    def test_classify_location_tier(self):
        assert classify_location_tier("青州城") == "city"
        assert classify_location_tier("青云山") == "mountain"
        assert classify_location_tier("九州") == "province"
        assert classify_location_tier("张三") == "unknown"

    def test_is_likely_location(self):
        assert is_likely_location("青州城") is True
        assert is_likely_location("青云山") is True
        assert is_likely_location("孙悟空") is False

    def test_is_generic_name(self):
        assert is_generic_name("众人") is True
        assert is_generic_name("妈妈") is True
        assert is_generic_name("孙悟空") is False

    def test_is_nickname_or_title(self):
        assert is_nickname_or_title("韩前辈") is True
        assert is_nickname_or_title("孙悟空") is False

    def test_pick_canonical(self):
        members = ["猪八戒", "八戒", "老猪"]
        freq = {"猪八戒": 182, "八戒": 1700, "老猪": 50}
        assert pick_canonical(members, freq) == "猪八戒"


# ═══════════════════════════════════════════════════════════════
# 2. EntityPreScanner (#15) 纯函数
# ═══════════════════════════════════════════════════════════════
class TestScanChapter:
    def test_dialogue_attribution(self):
        content = "孙悟空说：快走。猪八戒道：来了。"
        cands = _scan_chapter(content, 1)
        assert "孙悟空" in cands
        assert "猪八戒" in cands

    def test_generic_filtered(self):
        content = "众人说：快走。大家道：来了。"
        cands = _scan_chapter(content, 1)
        for name in cands:
            assert name not in ("众人", "大家")

    def test_location_suffix_type(self):
        content = "锦城繁华，青云山高耸。"
        cands = _scan_chapter(content, 1)
        # 末字为地点后缀的候选应判为 location
        for name, info in cands.items():
            if name in ("锦城", "青云山"):
                assert info["type"] == "location"


class TestAggregateCandidates:
    def test_frequency_threshold(self):
        results = [
            {"孙悟空": {"name": "孙悟空", "type": "character", "frequency": 1, "chapter_no": 1, "source": "dialogue"}},
            {"孙悟空": {"name": "孙悟空", "type": "character", "frequency": 2, "chapter_no": 2, "source": "ngram"}},
        ]
        agg = _aggregate_candidates(results)
        # 频次 3 >= MIN_FREQUENCY(3) → 进入候选
        assert any(c["name"] == "孙悟空" for c in agg)

    def test_below_threshold_excluded(self):
        results = [
            {"路人甲": {"name": "路人甲", "type": "character", "frequency": 1, "chapter_no": 1, "source": "dialogue"}},
        ]
        agg = _aggregate_candidates(results)
        assert all(c["name"] != "路人甲" for c in agg)

    def test_type_voting(self):
        results = [
            {"青州城": {"name": "青州城", "type": "character", "frequency": 1, "chapter_no": 1, "source": "jieba"}},
            {"青州城": {"name": "青州城", "type": "location", "frequency": 2, "chapter_no": 2, "source": "ngram"}},
            {"青州城": {"name": "青州城", "type": "location", "frequency": 2, "chapter_no": 3, "source": "jieba"}},
        ]
        agg = _aggregate_candidates(results)
        entry = next(c for c in agg if c["name"] == "青州城")
        assert entry["type"] == "location"  # 类型投票: location 2票 > character 1票


# ═══════════════════════════════════════════════════════════════
# 3. Lineage Lock (#21) 纯函数
# ═══════════════════════════════════════════════════════════════
class TestResolveRelationshipTypes:
    def test_no_conflict_passthrough(self):
        rels = [
            {"source": "A", "target": "B", "predicate": "sibling_of", "valid_from_chapter": 1},
            {"source": "A", "target": "C", "predicate": "ally_of", "valid_from_chapter": 1},
        ]
        resolved, stats = resolve_relationship_types(rels)
        assert len(resolved) == 2
        assert stats["locked"] == 0 and stats["voted"] == 0

    def test_blood_lock_with_3_chapters(self):
        # A-B: sibling_of 3章 + spouse_of 1章 → 血缘锁定 sibling_of
        rels = [
            {"source": "A", "target": "B", "predicate": "sibling_of", "valid_from_chapter": 1},
            {"source": "A", "target": "B", "predicate": "sibling_of", "valid_from_chapter": 2},
            {"source": "A", "target": "B", "predicate": "sibling_of", "valid_from_chapter": 3},
            {"source": "A", "target": "B", "predicate": "spouse_of", "valid_from_chapter": 4},
        ]
        resolved, stats = resolve_relationship_types(rels)
        assert stats["locked"] == 1
        assert all(r["predicate"] == "sibling_of" for r in resolved)
        assert len(resolved) == 3

    def test_blood_lock_insufficient_evidence_falls_to_vote(self):
        # sibling_of 仅2章 + spouse_of 3章 → 血缘证据不足, 频次投票 spouse_of 胜
        rels = [
            {"source": "A", "target": "B", "predicate": "sibling_of", "valid_from_chapter": 1},
            {"source": "A", "target": "B", "predicate": "sibling_of", "valid_from_chapter": 2},
            {"source": "A", "target": "B", "predicate": "spouse_of", "valid_from_chapter": 3},
            {"source": "A", "target": "B", "predicate": "spouse_of", "valid_from_chapter": 4},
            {"source": "A", "target": "B", "predicate": "spouse_of", "valid_from_chapter": 5},
        ]
        resolved, stats = resolve_relationship_types(rels)
        assert stats["voted"] == 1
        assert all(r["predicate"] == "spouse_of" for r in resolved)

    def test_frequency_voting(self):
        # 非血缘冲突: mentor_of 1章 vs enemy_of 3章 → enemy_of 胜
        rels = [
            {"source": "A", "target": "B", "predicate": "mentor_of", "valid_from_chapter": 1},
            {"source": "A", "target": "B", "predicate": "enemy_of", "valid_from_chapter": 2},
            {"source": "A", "target": "B", "predicate": "enemy_of", "valid_from_chapter": 3},
            {"source": "A", "target": "B", "predicate": "enemy_of", "valid_from_chapter": 4},
        ]
        resolved, stats = resolve_relationship_types(rels)
        assert stats["voted"] == 1
        assert all(r["predicate"] == "enemy_of" for r in resolved)

    def test_empty(self):
        resolved, stats = resolve_relationship_types([])
        assert resolved == []
        assert stats["pairs"] == 0

    def test_min_chapters_constant(self):
        assert LINEAGE_LOCK_MIN_CHAPTERS == 3


# ═══════════════════════════════════════════════════════════════
# 4. 数据库级: pre_scan_novel / resolve_novel_relationship_conflicts
# ═══════════════════════════════════════════════════════════════
@pytest.fixture
def tmp_db(monkeypatch):
    """创建临时 app.db (含 entity_dictionary 表), patch 各 service 的 get_standalone_db。"""
    _tmp_base = Path(__file__).resolve().parent / ".pytest_tmp"
    _tmp_base.mkdir(parents=True, exist_ok=True)
    import tempfile
    db_path = Path(tempfile.mkdtemp(dir=str(_tmp_base))) / "test_app.db"

    async def _make_db():
        db = await aiosqlite.connect(str(db_path), isolation_level=None)
        db.row_factory = aiosqlite.Row
        await db.execute("PRAGMA journal_mode=WAL;")
        await db.execute("PRAGMA synchronous=NORMAL;")
        await db.execute("""CREATE TABLE IF NOT EXISTS novels (
            id TEXT PRIMARY KEY, title TEXT DEFAULT ''
        )""")
        await db.execute("""CREATE TABLE IF NOT EXISTS chapters (
            id TEXT PRIMARY KEY,
            novel_id TEXT NOT NULL,
            title TEXT NOT NULL,
            content TEXT DEFAULT '',
            chapter_number INTEGER NOT NULL,
            word_count INTEGER DEFAULT 0,
            status TEXT DEFAULT 'draft',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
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
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )""")
        await db.execute("""CREATE TABLE IF NOT EXISTS world_relationships (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            source_id INTEGER NOT NULL,
            target_id INTEGER NOT NULL,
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
            relation_type TEXT DEFAULT '',
            confidence REAL DEFAULT 1.0,
            auto_extracted INTEGER DEFAULT 0,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )""")
        await db.execute("""CREATE TABLE IF NOT EXISTS entity_dictionary (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            name TEXT NOT NULL,
            entity_type TEXT NOT NULL DEFAULT 'character',
            frequency INTEGER DEFAULT 0,
            confidence REAL DEFAULT 0.0,
            aliases TEXT DEFAULT '[]',
            source TEXT DEFAULT 'pre_scan',
            tier TEXT DEFAULT '',
            last_seen_chapter INTEGER,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(novel_id, name)
        )""")
        return db

    async def _fake_get_standalone_db(name: str = "app"):
        return await _make_db()

    monkeypatch.setattr("app.services.entity_pre_scanner.get_standalone_db", _fake_get_standalone_db)
    monkeypatch.setattr("app.services.lineage_lock.get_standalone_db", _fake_get_standalone_db)
    monkeypatch.setattr("app.services.world_incremental_extractor.get_standalone_db", _fake_get_standalone_db)
    monkeypatch.setattr("app.services.world_fast_extractor.get_standalone_db", _fake_get_standalone_db)
    return _fake_get_standalone_db


@pytest.mark.asyncio
async def test_pre_scan_novel_writes_dictionary(tmp_db):
    """#15: pre_scan_novel 扫描章节并写入 entity_dictionary。"""
    from app.services.entity_pre_scanner import load_dictionary_entities, pre_scan_novel

    db = await tmp_db()
    try:
        await db.execute("INSERT INTO novels (id, title) VALUES ('n1', '测试小说')")
        await db.execute(
            "INSERT INTO chapters (novel_id, chapter_number, title, content) VALUES "
            "('n1',1,'第一章','孙悟空说：快走。孙悟空道：来了。孙悟空笑道：好。'),"
            "('n1',2,'第二章','孙悟空说：走。猪八戒道：好。孙悟空笑道：妙。'),"
            "('n1',3,'第三章','孙悟空说：快。猪八戒道：走。孙悟空笑道：好。')"
        )
    finally:
        await db.close()

    result = await pre_scan_novel("n1")
    assert result["chapters"] == 3
    assert result["candidates"] >= 1

    dict_entities = await load_dictionary_entities("n1")
    names = {e["name"] for e in dict_entities}
    assert "孙悟空" in names, "高频角色应进入预扫描词典"


@pytest.mark.asyncio
async def test_pre_scan_idempotent(tmp_db):
    """#15: 预扫描幂等 (重复执行不产生重复行)。"""
    from app.services.entity_pre_scanner import pre_scan_novel

    db = await tmp_db()
    try:
        await db.execute("INSERT INTO novels (id, title) VALUES ('n2', '测试小说')")
        await db.execute(
            "INSERT INTO chapters (novel_id, chapter_number, title, content) VALUES "
            "('n2',1,'第一章','孙悟空说：快走。孙悟空道：来了。孙悟空笑道：好。')"
        )
    finally:
        await db.close()

    await pre_scan_novel("n2")
    await pre_scan_novel("n2")

    db = await tmp_db()
    try:
        cursor = await db.execute(
            "SELECT COUNT(*) FROM entity_dictionary WHERE novel_id='n2' AND name='孙悟空'"
        )
        row = await cursor.fetchone()
        assert row[0] == 1, "幂等 upsert 不应产生重复行"
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_resolve_novel_relationship_conflicts(tmp_db):
    """#21: 全书级关系冲突消解 (血缘锁定软删除落败关系)。"""
    from app.services.lineage_lock import resolve_novel_relationship_conflicts

    db = await tmp_db()
    try:
        await db.execute("INSERT INTO novels (id, title) VALUES ('n3', '测试小说')")
        await db.execute(
            "INSERT INTO world_entities (novel_id, entity_type, name, canonical_name) VALUES "
            "('n3','character','张三','张三'),"
            "('n3','character','李四','李四')"
        )
        # 1=张三, 2=李四; sibling_of 3章 + spouse_of 1章 → 血缘锁定 sibling_of
        await db.execute(
            "INSERT INTO world_relationships (novel_id, source_id, target_id, predicate, valid_from_chapter, status, user_confirmed) VALUES "
            "('n3',1,2,'sibling_of',1,'active',0),"
            "('n3',1,2,'sibling_of',2,'active',0),"
            "('n3',1,2,'sibling_of',3,'active',0),"
            "('n3',1,2,'spouse_of',4,'active',0)"
        )
    finally:
        await db.close()

    result = await resolve_novel_relationship_conflicts("n3")
    assert result["locked"] == 1
    assert result["superseded"] == 1

    db = await tmp_db()
    try:
        cursor = await db.execute(
            "SELECT predicate, status FROM world_relationships WHERE novel_id='n3'"
        )
        rows = await cursor.fetchall()
        statuses = {r[0]: r[1] for r in rows}
        assert statuses["sibling_of"] == "active"
        assert statuses["spouse_of"] == "superseded", "落败的 spouse_of 应软删除"
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_resolve_conflicts_respects_user_confirmed(tmp_db):
    """#21: 用户已确认的关系不参与消解。"""
    from app.services.lineage_lock import resolve_novel_relationship_conflicts

    db = await tmp_db()
    try:
        await db.execute("INSERT INTO novels (id, title) VALUES ('n4', '测试小说')")
        await db.execute(
            "INSERT INTO world_entities (novel_id, entity_type, name, canonical_name) VALUES "
            "('n4','character','张三','张三'),"
            "('n4','character','李四','李四')"
        )
        # spouse_of 用户已确认 (user_confirmed=1) → 不参与消解
        await db.execute(
            "INSERT INTO world_relationships (novel_id, source_id, target_id, predicate, valid_from_chapter, status, user_confirmed) VALUES "
            "('n4',1,2,'spouse_of',1,'active',1),"
            "('n4',1,2,'sibling_of',1,'active',0)"
        )
    finally:
        await db.close()

    result = await resolve_novel_relationship_conflicts("n4")
    assert result["superseded"] == 0, "用户确认的关系不应被自动消解"

    db = await tmp_db()
    try:
        cursor = await db.execute(
            "SELECT predicate, status FROM world_relationships WHERE novel_id='n4'"
        )
        rows = await cursor.fetchall()
        assert len(rows) == 2, "两条关系都应保留"
    finally:
        await db.close()


# ═══════════════════════════════════════════════════════════════
# 5. SER 接入验证 (#15/#22/#21 进入真实业务链路)
# ═══════════════════════════════════════════════════════════════
class TestSERIntegration:
    def test_incremental_extractor_calls_fact_validator(self):
        """world_incremental_extractor 必须真实调用 FactValidator。"""
        p = Path(__file__).resolve().parents[1] / "app" / "services" / "world_incremental_extractor.py"
        text = p.read_text(encoding="utf-8")
        assert "fact_validator" in text, "#22: 增量提取未接入 FactValidator"
        assert "validate_extraction" in text, "#22: 增量提取未调用 validate_extraction"

    def test_fast_extractor_calls_fact_validator(self):
        """world_fast_extractor 必须真实调用 FactValidator。"""
        p = Path(__file__).resolve().parents[1] / "app" / "services" / "world_fast_extractor.py"
        text = p.read_text(encoding="utf-8")
        assert "fact_validator" in text, "#22: 快速提取未接入 FactValidator"

    def test_extractors_load_dictionary_entities(self):
        """两个提取器的 _load_known_entities 必须并入 entity_dictionary 预扫描词典。"""
        inc = Path(__file__).resolve().parents[1] / "app" / "services" / "world_incremental_extractor.py"
        fast = Path(__file__).resolve().parents[1] / "app" / "services" / "world_fast_extractor.py"
        inc_text = inc.read_text(encoding="utf-8")
        fast_text = fast.read_text(encoding="utf-8")
        assert "entity_dictionary" in inc_text, "#15: 增量提取未并入预扫描词典"
        assert "entity_dictionary" in fast_text, "#15: 快速提取未并入预扫描词典"
        assert "pre_scan" in inc_text, "#15: 增量提取未标记 pre_scan 候选"
        assert "pre_scan" in fast_text, "#15: 快速提取未标记 pre_scan 候选"

    def test_incremental_extractor_calls_lineage_resolution(self):
        """batch_llm_extract 完成后必须调用血缘锁定消解。"""
        p = Path(__file__).resolve().parents[1] / "app" / "services" / "world_incremental_extractor.py"
        text = p.read_text(encoding="utf-8")
        assert "resolve_novel_relationship_conflicts" in text, "#21: 批量提取未接入血缘锁定消解"

    def test_reader_exposes_prescan(self):
        """预扫描能力归属 AI-Reader（M2 不再维护第二套实体理解）。

        v4.1 #15 的 creative.py /world/pre-scan 端点已随 M2 架构收敛删除：
        AI-Reader prescan.py 统一承担实体预扫描（/api/reader/novels/{id}/prescan）。
        M2 extractor 仍通过 entity_dictionary 消费预扫描词典（上一用例断言）。
        """
        p = Path(__file__).resolve().parents[1] / "app" / "reader_v2" / "api" / "routes" / "prescan.py"
        text = p.read_text(encoding="utf-8")
        assert '"/novels/{novel_id}/prescan"' in text, "#15: reader_v2 未暴露预扫描端点"
        assert "EntityPreScanner" in text, "#15: reader_v2 prescan 未使用 EntityPreScanner"

    def test_lineage_resolution_service_internal(self):
        """血缘锁定消解由 extractor 服务内部调用（无独立 HTTP 端点）。

        v4.1 #21 的 creative.py /world/relationships/resolve-conflicts 端点已随
        M2 架构收敛删除：消解逻辑由 world_incremental_extractor 在批量提取完成后
        内部调用，AI-Reader 冲突页承担展示职责。
        """
        p = Path(__file__).resolve().parents[1] / "app" / "api" / "creative.py"
        text = p.read_text(encoding="utf-8")
        assert '"/world/relationships/resolve-conflicts"' not in text, "#21: 消解端点应已随 M2 收敛删除"
        assert '"/world/detect-contradictions"' in text, "#21: M2 一致性检查端点应保留"
        assert '"/swarm/debate/start"' in text, "#21: M2 剧情模拟端点应保留"

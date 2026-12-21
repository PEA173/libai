"""批4 人物图谱单测：分类/增删改/去重合并/抑制不复活/抽取清洗。"""
from __future__ import annotations

import aiosqlite
import pytest

from app.services import character_graph as cg


async def _make_db(tmp_path):
    db = await aiosqlite.connect(str(tmp_path / "graph.db"))
    db.row_factory = aiosqlite.Row
    await db.executescript(
        """
        CREATE TABLE characters (
            id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT, name TEXT,
            alias TEXT DEFAULT '', description TEXT DEFAULT '',
            personality TEXT DEFAULT '', background TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE character_relationships (
            id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT,
            source_character_id INTEGER, target_character_id INTEGER,
            relation_type TEXT DEFAULT '', affinity_score INTEGER DEFAULT 0,
            description TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE entity_dictionary (
            id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT, name TEXT,
            canonical_name TEXT, status TEXT DEFAULT 'active',
            updated_at TIMESTAMP);
        """
    )
    await db.commit()
    return db


@pytest.mark.parametrize("rel,cat", [
    ("父亲", "family"), ("兄妹", "family"), ("妻子", "intimate"), ("道侣", "intimate"),
    ("师父", "mentor"), ("师徒", "mentor"), ("宿敌", "hostile"), ("仇人", "hostile"),
    ("盟友", "ally"), ("同盟", "ally"), ("上司", "hierarchical"), ("主仆", "hierarchical"),
    ("朋友", "social"), ("同门", "social"), ("师兄", "social"), ("路过", "other"),
])
def test_infer_category(rel, cat):
    assert cg.infer_category(rel) == cat


def test_infer_category_explicit_wins():
    assert cg.infer_category("夫妻", "family") == "intimate"  # 文本为准，模型标错不算
    assert cg.infer_category("路过", "hostile") == "hostile"
    assert cg.infer_category("师父", "bogus") == "mentor"


@pytest.mark.asyncio
async def test_create_update_delete_character(tmp_path):
    db = await _make_db(tmp_path)
    a = await cg.create_character(db, "n1", "林渊", "剑修少年", "青云宗", "主角")
    await db.commit()
    with pytest.raises(cg.GraphError):
        await cg.create_character(db, "n1", "林渊")
    await cg.update_character(db, "n1", a["id"], {"name": "林渊之", "description": "改了简介"})
    await db.commit()
    hidden = await cg.hidden_keys(db, "n1")
    assert cg.person_key("林渊") in hidden["person"]  # 旧名抑制，推演不冒双胞胎
    b = await cg.create_character(db, "n1", "苏晚")
    rel = await cg.create_relation(db, "n1", "林渊之", "苏晚", "道侣")
    await db.commit()
    out = await cg.delete_character(db, "n1", a["id"])
    await db.commit()
    assert out["relations_deleted"] == 1
    hidden = await cg.hidden_keys(db, "n1")
    assert cg.person_key("林渊之") in hidden["person"]
    assert rel["id"]
    await db.close()


@pytest.mark.asyncio
async def test_relation_crud_and_dedup(tmp_path):
    db = await _make_db(tmp_path)
    await cg.create_character(db, "n1", "沈孤鸿")
    res = await cg.create_relation(db, "n1", "沈孤鸿", "林渊", "师父")
    await db.commit()
    assert res["created_persons"] == ["林渊"]  # 不在库自动建并明示
    with pytest.raises(cg.GraphError):
        await cg.create_relation(db, "n1", "林渊", "沈孤鸿", "师父")  # 反向同类型也算重复
    await cg.update_relation(db, "n1", res["id"], {"relation_type": "宿敌"})
    await db.commit()
    await cg.delete_relation(db, "n1", res["id"])
    await db.commit()
    hidden = await cg.hidden_keys(db, "n1")
    assert cg.relation_key("沈孤鸿", "林渊", "宿敌") in hidden["relation"]
    with pytest.raises(cg.GraphError):
        await cg.create_relation(db, "n1", "林渊", "林渊", "朋友")
    await db.close()


@pytest.mark.asyncio
async def test_import_extracted_merges_same_name(tmp_path):
    db = await _make_db(tmp_path)
    await cg.create_character(db, "n1", "林渊", "", "", "主角")
    await db.commit()
    out = await cg.import_extracted(
        db, "n1",
        [{"name": "林渊", "description": "补上的简介", "faction": "青云宗"},
         {"name": "苏晚", "description": "医修"}],
        [{"source": "林渊", "target": "苏晚", "relation_type": "道侣"},
         {"source": "苏晚", "target": "林渊", "relation_type": "道侣"}],
    )
    await db.commit()
    assert out == {"characters_added": 1, "characters_merged": 1,
                   "relations_added": 1, "relations_merged": 1}
    async with db.execute("SELECT description, faction FROM characters WHERE name='林渊'") as cur:
        row = await cur.fetchone()
    assert row[0] == "补上的简介" and row[1] == "青云宗"  # 只补空不覆盖定位
    await db.close()


def test_clean_extracted_filters_generic_and_marks_exists():
    out = cg.clean_extracted(
        {"characters": [{"name": "林渊"}, {"name": "路人甲"}, {"name": "苏晚"}, {"name": "苏晚"}],
         "relationships": [{"source": "林渊", "target": "苏晚", "relation_type": "道侣"},
                           {"source": "苏晚", "target": "林渊", "relation_type": "道侣"}]},
        ["林渊"],
    )
    assert [c["name"] for c in out["characters"]] == ["林渊", "苏晚"]
    assert out["characters"][0]["exists"] is True
    assert len(out["relationships"]) == 1
    assert out["relationships"][0]["category"] == "intimate"

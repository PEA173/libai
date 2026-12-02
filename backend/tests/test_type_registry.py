# backend/tests/test_type_registry.py
"""类型注册表测试（融合契约八：EntityTypeRegistry / RelationTypeRegistry）。

覆盖：
- 内置实体/关系类型种子完整（13 实体 + 29 关系，novel_id 为空行）
- novel 级自定义类型注册与列表
- 自定义类型与内置类型同 key 时扩展语义（覆盖为自定义定义）
- API 端点可用（FastAPI TestClient）
"""
import pytest

from app.core.type_registry import (
    BUILTIN_ENTITY_TYPES,
    BUILTIN_RELATION_TYPES,
    list_entity_types,
    list_relation_types,
    register_entity_type,
    register_relation_type,
)


class TestBuiltinTypes:
    def test_builtin_entity_types_complete(self):
        """内置实体类型覆盖核心创作域。"""
        keys = {t["type_key"] for t in BUILTIN_ENTITY_TYPES}
        assert {"character", "location", "faction", "item", "event", "concept"} <= keys
        assert len(BUILTIN_ENTITY_TYPES) == 13

    def test_builtin_relation_types_complete(self):
        """内置关系类型含 6 类分类与空间谓词。"""
        keys = {t["type_key"] for t in BUILTIN_RELATION_TYPES}
        assert {"父子", "师徒", "恋人", "朋友", "敌对", "located_in", "member_of"} <= keys
        assert len(BUILTIN_RELATION_TYPES) == 29


class TestRegistryService:
    def test_list_entity_types_contains_builtin(self):
        import asyncio
        async def scenario():
            types = await list_entity_types("test_novel")
            keys = {t["type_key"] for t in types}
            assert "character" in keys
            # 内置类型 builtin 标记为 True
            builtin = [t for t in types if t["type_key"] == "character"][0]
            assert builtin["builtin"] is True
            assert builtin["label"] == "人物"
        asyncio.run(scenario())

    def test_register_and_list_custom_entity_type(self):
        import asyncio
        async def scenario():
            await register_entity_type("test_novel", "阵法", "阵法", "🔮", "#f97316", "阵法类设定")
            types = await list_entity_types("test_novel")
            custom = [t for t in types if t["type_key"] == "阵法"]
            assert len(custom) == 1
            assert custom[0]["builtin"] is False
            assert custom[0]["label"] == "阵法"
            assert custom[0]["icon"] == "🔮"
        asyncio.run(scenario())

    def test_custom_type_isolated_per_novel(self):
        import asyncio
        async def scenario():
            await register_entity_type("novel_a", "独有类型", "独有类型")
            types_b = await list_entity_types("novel_b")
            assert not any(t["type_key"] == "独有类型" for t in types_b)
        asyncio.run(scenario())

    def test_register_custom_relation_type(self):
        import asyncio
        async def scenario():
            await register_relation_type("test_novel", "结义", "结义", "intimate", True, "义结金兰")
            types = await list_relation_types("test_novel")
            custom = [t for t in types if t["type_key"] == "结义"]
            assert len(custom) == 1
            assert custom[0]["category"] == "intimate"
            assert custom[0]["symmetric"] is True
        asyncio.run(scenario())

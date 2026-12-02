import pytest
from unittest.mock import patch, AsyncMock
from app.services.world_axiom_service import get_world_axioms, format_world_axioms_for_prompt


@pytest.mark.asyncio
async def test_get_world_axioms_categorization():
    """验证世界观公理多维度自动分类（战力/境界、天道法则、阵营势力）"""
    mock_rows = [
        {
            "id": 1,
            "category": "境界划分",
            "title": "元婴九变",
            "content": "突破元婴期可掌瞬移",
            "rules": "结丹修士绝不可瞬移，违者经脉寸断",
        },
        {
            "id": 2,
            "category": "天道法则",
            "title": "纯阳天劫",
            "content": "飞升必经九重九道灭世神雷",
            "rules": "天劫不可外借法宝代扛，代扛者同受天诛",
        },
        {
            "id": 3,
            "category": "宗门势力",
            "title": "青云剑宗",
            "content": "天下第一名门正派",
            "rules": "",
        },
        {
            "id": 4,
            "category": "普通设定",
            "title": "灵石兑换比",
            "content": "一上品灵石等于百中品灵石",
            "rules": "",
        },
    ]

    mock_db = AsyncMock()
    mock_cursor = AsyncMock()
    mock_cursor.fetchall.return_value = mock_rows
    mock_db.execute.return_value = mock_cursor

    with patch("app.services.world_axiom_service.get_db") as mock_get_db:
        mock_get_db.return_value.__aenter__.return_value = mock_db

        result = await get_world_axioms("novel_test_01")
        assert result["novel_id"] == "novel_test_01"
        assert len(result["cultivation_axioms"]) == 1
        assert result["cultivation_axioms"][0]["title"] == "元婴九变"

        assert len(result["rule_axioms"]) == 1
        assert result["rule_axioms"][0]["title"] == "纯阳天劫"

        assert len(result["faction_axioms"]) == 1
        assert result["faction_axioms"][0]["title"] == "青云剑宗"

        assert len(result["general_settings"]) == 1
        assert result["general_settings"][0]["title"] == "灵石兑换比"


@pytest.mark.asyncio
async def test_format_world_axioms_for_prompt():
    """验证公理提示词拼装包含战力铁律与天道法则"""
    mock_rows = [
        {
            "id": 1,
            "category": "境界战力",
            "title": "金丹与筑基之别",
            "content": "金丹威压可直接禁锢筑基期飞行",
            "rules": "不可越阶反杀金丹修士",
        },
        {
            "id": 2,
            "category": "法则禁忌",
            "title": "绝灵之地",
            "content": "死海之上万法皆寂",
            "rules": "禁止使用任何飞剑符箓",
        },
    ]

    mock_db = AsyncMock()
    mock_cursor = AsyncMock()
    mock_cursor.fetchall.return_value = mock_rows
    mock_db.execute.return_value = mock_cursor

    with patch("app.services.world_axiom_service.get_db") as mock_get_db:
        mock_get_db.return_value.__aenter__.return_value = mock_db

        prompt = await format_world_axioms_for_prompt("novel_test_02")
        assert "【绝对战力公理" in prompt
        assert "不可越阶反杀金丹修士" in prompt
        assert "【天道法则与世界禁忌" in prompt
        assert "禁止使用任何飞剑符箓" in prompt


@pytest.mark.asyncio
async def test_format_world_axioms_empty():
    """验证无设定时平滑返回空字符串，不产生垃圾提示词"""
    mock_db = AsyncMock()
    mock_cursor = AsyncMock()
    mock_cursor.fetchall.return_value = []
    mock_db.execute.return_value = mock_cursor

    with patch("app.services.world_axiom_service.get_db") as mock_get_db:
        mock_get_db.return_value.__aenter__.return_value = mock_db

        prompt = await format_world_axioms_for_prompt("novel_test_empty")
        assert prompt == ""

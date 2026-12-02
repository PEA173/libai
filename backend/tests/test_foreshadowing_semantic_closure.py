import pytest
from unittest.mock import AsyncMock, MagicMock
from app.services.hybrid_search import HybridSearchEngine
from app.services.discovery_engine import DiscoveryHub


@pytest.mark.asyncio
async def test_wakeup_decorated_and_sub_keyword():
    mock_db = AsyncMock()
    mock_db.row_factory = None
    engine = HybridSearchEngine(db_session=mock_db, chroma_collection=MagicMock())

    cursor = AsyncMock()
    cursor.fetchall = AsyncMock(return_value=[
        (1, "【九幽冥石】", "炼制仙器的核心材料", "mainline", "planted"),
        (2, "母亲的遗物（黑龙戒）", "神秘的龙形戒指", "sub", "planted"),
        (3, "完全不相关的伏笔", "无匹配", "mainline", "planted"),
    ])
    mock_db.execute = AsyncMock(return_value=cursor)

    # 包含去除修饰词的 九幽冥石，以及提取的核心实体词 黑龙戒
    active_chunk = "他在深渊底部找到了九幽冥石，顺手戴上了黑龙戒。"
    suggestions = await engine.check_and_wakeup_foreshadowing(
        novel_id=1, active_chunk=active_chunk
    )

    assert len(suggestions) == 2
    matched_ids = {s["foreshadowing_id"] for s in suggestions}
    assert matched_ids == {1, 2}


@pytest.mark.asyncio
async def test_resolve_foreshadowings_fuzzy_tolerant():
    mock_db = AsyncMock()
    hub = DiscoveryHub(mock_db)

    # 模拟数据库中待回收的伏笔
    planted = [
        (10, "【太阴断魂草】", "剧毒之物"),
        (20, "神秘残卷（下篇）", "记载无上心法"),
    ]

    mock_cur = AsyncMock()
    mock_cur.fetchall = AsyncMock(return_value=planted)
    mock_db.execute = AsyncMock(return_value=mock_cur)
    mock_cur.__aenter__ = AsyncMock(return_value=mock_cur)
    mock_cur.__aexit__ = AsyncMock(return_value=None)

    # 提交回收项（标题去除了书名号，或者属于子串）
    resolve_items = [
        {"title": "太阴断魂草"},  # 剔除【】后完全匹配
        {"title": "神秘残卷"},    # 子串包含匹配
    ]

    resolved_count = await hub._resolve_foreshadowings(
        novel_id=100, items=resolve_items, chapter_title="第20章 秘境收宝"
    )

    assert resolved_count == 2
    # 验证确实执行了更新和提交
    assert mock_db.execute.call_count >= 3
    mock_db.commit.assert_awaited_once()

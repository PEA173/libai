import pytest
from unittest.mock import patch, MagicMock, AsyncMock
from app.services.state_delta_service import StateDeltaService
from app.services.outline_analysis_sync import get_unified_3d_graph_data


def test_extract_social_delta_heuristic():
    """验证从正文启发式提取社交敌友关系与好感度增量"""
    content = "韩立与墨大夫反目成仇，墨大夫夺舍未遂，两人立下死仇。随后韩立对南宫婉暗生情愫。"
    patch_data = StateDeltaService.extract_delta_heuristic(
        novel_id="test_novel_01",
        chapter_no=12,
        content=content,
        chapter_title="第十二章 决裂"
    )

    social_deltas = patch_data.get("social_delta", [])
    assert len(social_deltas) >= 2

    # 验证死仇被赋予负好感度
    hostile = [s for s in social_deltas if "墨大夫" in s.get("target", "") or "反目成仇" in s.get("relation", "")]
    assert len(hostile) > 0
    assert hostile[0]["affinity_delta"] < 0

    # 验证情愫被赋予正向好感度
    intimate = [s for s in social_deltas if "南宫婉" in s.get("target", "") or "情愫" in s.get("relation", "")]
    assert len(intimate) > 0
    assert intimate[0]["affinity_delta"] > 0


def test_sync_state_delta_to_graph_db():
    """验证 save_patch 时自动回写 character_relationships 与 characters 表"""
    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_conn.cursor.return_value = mock_cursor

    # 模拟 characters 表已有韩立(id=101)与墨大夫(id=102)
    mock_cursor.fetchall.return_value = [
        {"id": 101, "name": "韩立"},
        {"id": 102, "name": "墨大夫"},
    ]
    # 模拟已有关系
    mock_cursor.fetchone.return_value = {
        "id": 501,
        "affinity_score": 20,
    }

    sample_patch = {
        "patch_id": "patch_test_101",
        "novel_id": "novel_graph_01",
        "chapter_no": 15,
        "chapter_title": "测试章",
        "realm_delta": {"韩立": "结丹初期"},
        "inventory_delta": [{"action": "gain", "item": "掌天瓶"}],
        "health_delta": ["经脉微损"],
        "social_delta": [
            {
                "source": "韩立",
                "target": "墨大夫",
                "relation": "宿敌",
                "affinity_delta": -80,
                "desc": "夺舍决裂",
            }
        ],
        "active_deadlines": [],
        "summary": "测试摘要",
        "verified": True,
    }

    with patch("app.services.state_delta_service._get_db", return_value=mock_conn):
        saved = StateDeltaService.save_patch(sample_patch)
        assert saved["patch_id"] == "patch_test_101"

        # 验证是否执行了 UPDATE character_relationships 更新好感度 (20 - 80 = -60)
        update_calls = [
            call for call in mock_cursor.execute.call_args_list
            if "UPDATE character_relationships" in str(call)
        ]
        assert len(update_calls) > 0
        args = update_calls[0][0][1]
        assert args[0] == "宿敌"
        assert args[1] == -60


@pytest.mark.asyncio
async def test_get_unified_3d_graph_data_merges_state_delta():
    """验证 3D 图谱数据拉取时成功融合状态机最新物理镜像 (境界/法宝/伤势)"""
    mock_app_db = MagicMock()
    mock_cur = AsyncMock()
    # 模拟 app.db 角色与关系
    mock_cur.fetchall.side_effect = [
        [{"id": 1, "name": "韩立", "alias": "韩老魔", "description": "谨慎", "personality": "稳健", "background": "散修"}],
        [],  # 关系
    ]
    
    # 模拟 async with app_db.execute(...)
    mock_cm = AsyncMock()
    mock_cm.__aenter__.return_value = mock_cur
    mock_cm.__aexit__.return_value = None
    mock_app_db.execute.return_value = mock_cm
    mock_app_db.close = AsyncMock()

    mock_accumulated_state = {
        "accumulated_realms": {"韩立": "结丹中期"},
        "inventory_ledger": {
            "绿罗凤翅": {"status": "held", "last_chapter": 10},
            "辟邪神雷": {"status": "held", "last_chapter": 11},
        },
        "current_health_injuries": [{"injury": "右臂受创", "from_chapter": 11}],
    }

    with patch("app.core.database.get_standalone_db", AsyncMock(return_value=mock_app_db)), \
         patch("app.reader_v2.services.visualization_service.get_analyzed_range", AsyncMock(return_value=(0, 0))), \
         patch("app.services.state_delta_service.StateDeltaService.get_accumulated_state", return_value=mock_accumulated_state):

        graph_data = await get_unified_3d_graph_data("novel_state_fusion_01")
        assert "nodes" in graph_data
        nodes = graph_data["nodes"]
        assert len(nodes) == 1
        hanli = nodes[0]
        assert hanli["name"] == "韩立"
        # 验证境界、持有物品与伤势融合成功
        assert hanli["realm"] == "结丹中期"
        assert "绿罗凤翅" in hanli["inventory"]
        assert hanli["health_status"] == "右臂受创"
        assert hanli["val"] >= 20  # 动态提权

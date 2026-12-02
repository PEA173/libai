# backend/tests/test_prompt_layer_assembler.py
"""PromptLayerAssembler 单元测试"""
import pytest
from unittest.mock import AsyncMock, patch, MagicMock
from app.core.prompt_layer_assembler import PromptLayerAssembler


@pytest.fixture
def assembler():
    return PromptLayerAssembler()


def test_layer1_static_is_cached(assembler):
    """层 1 静态规则应作为类属性缓存，连续调用返回同一对象"""
    text1 = assembler.assemble_layer1_static([])
    text2 = assembler.assemble_layer1_static([])
    # 内容相同
    assert text1 == text2
    # 包含基础身份声明
    assert "Aris" in text1 or "Agent" in text1
    # 包含输出格式要求
    assert "tool_call" in text1 or "输出格式" in text1


def test_layer1_static_contains_tools(assembler):
    """层 1 应包含工具列表"""
    tools = [
        {"name": "test_tool", "description": "A test tool"},
        {"name": "another_tool", "description": "Another tool"},
    ]
    text = assembler.assemble_layer1_static(tools)
    assert "test_tool" in text
    assert "another_tool" in text


def test_layer1_static_no_dynamic_vars(assembler):
    """层 1 绝对不能包含动态变量（工程状态/迭代轮次/前端页面）"""
    text = assembler.assemble_layer1_static([])
    forbidden = ["章节进度", "迭代轮次", "活跃页面", "当前页面", "累计字数"]
    for kw in forbidden:
        assert kw not in text, f"层 1 不应包含动态变量: {kw}"


@pytest.mark.asyncio
async def test_layer2_settings_uses_hash_freezer(assembler):
    """层 2 应通过 ContextHashFreezer 获取设定背景"""
    mock_freezer = AsyncMock()
    mock_freezer.get_settings.return_value = ("== 核心角色档案 ==\n- 张三", "abc123def456")

    # 实现使用局部 import: from app.core.context_hash_freezer import get_context_hash_freezer
    # 故 patch 源模块 app.core.context_hash_freezer.get_context_hash_freezer
    with patch('app.core.context_hash_freezer.get_context_hash_freezer', return_value=mock_freezer):
        text, hash_val = await assembler.assemble_layer2_settings(novel_id=1)

    assert "张三" in text
    assert hash_val == "abc123def456"
    # 实现以位置参数调用 freezer.get_settings(novel_id)，故断言调整为位置参数
    mock_freezer.get_settings.assert_called_once_with(1)


@pytest.mark.asyncio
async def test_layer4_dynamic_contains_engineering_status(assembler):
    """层 4 应包含工程状态（章节进度/字数/伏笔等）"""
    loop_context = {
        "novel_id": 1,
        "turn_count": 3,
        "max_iterations": 5,
        "tool_calls_made": 7,
        "active_goal": "完成第三章",
    }

    mock_db = AsyncMock()
    mock_cursor = AsyncMock()
    mock_cursor.fetchone.return_value = (10, 5, 25000)  # total, published, total_words
    mock_db.execute.return_value = mock_cursor

    with patch('app.core.database.get_standalone_db', return_value=mock_db):
        text = await assembler.assemble_layer4_dynamic(loop_context)

    assert "5/10" in text or "章节进度" in text
    assert "3/5" in text or "迭代轮次" in text
    assert "完成第三章" in text


@pytest.mark.asyncio
async def test_assemble_all_returns_four_layer_structure(assembler):
    """assemble_all 应返回 [layer1_system, layer2_system, ...history, layer4_user]"""
    mock_freezer = AsyncMock()
    mock_freezer.get_settings.return_value = ("设定背景", "hash123")

    mock_db = AsyncMock()
    mock_cursor = AsyncMock()
    mock_cursor.fetchone.return_value = (0, 0, 0)
    mock_db.execute.return_value = mock_cursor

    history = [
        {"role": "user", "content": "你好"},
        {"role": "assistant", "content": "你好！有什么可以帮你的？"},
    ]

    loop_context = {
        "novel_id": 1,
        "turn_count": 1,
        "max_iterations": 5,
        "tool_calls_made": 0,
        "active_goal": "测试",
    }

    # 实现使用局部 import: from app.core.context_hash_freezer import get_context_hash_freezer
    with patch('app.core.context_hash_freezer.get_context_hash_freezer', return_value=mock_freezer):
        with patch('app.core.database.get_standalone_db', return_value=mock_db):
            with patch('app.core.frontend_state_cache.frontend_state_cache.build_frontend_context_block', return_value=""):
                messages = await assembler.assemble_all(
                    novel_id=1,
                    history=history,
                    loop_context=loop_context,
                    tools_metadata=[],
                )

    # 层 1: system 消息
    assert messages[0]["role"] == "system"
    assert "Aris" in messages[0]["content"] or "Agent" in messages[0]["content"]

    # 层 2: system 消息
    assert messages[1]["role"] == "system"
    assert "设定背景" in messages[1]["content"]

    # 层 3: 历史消息（user + assistant）
    assert messages[2]["role"] == "user"
    assert messages[3]["role"] == "assistant"

    # 层 4: 最后一条 user 消息（动态参数）
    assert messages[-1]["role"] == "user"
    assert "迭代轮次" in messages[-1]["content"] or "turn_count" in messages[-1]["content"].lower()


@pytest.mark.asyncio
async def test_layer1_layer2_stable_across_dynamic_changes(assembler):
    """动态变量变化时，层 1 和层 2 的内容必须完全一致"""
    mock_freezer = AsyncMock()
    mock_freezer.get_settings.return_value = ("固定设定", "fixed_hash")

    mock_db = AsyncMock()
    mock_cursor = AsyncMock()
    mock_cursor.fetchone.return_value = (0, 0, 0)
    mock_db.execute.return_value = mock_cursor

    loop_context_1 = {
        "novel_id": 1, "turn_count": 1, "max_iterations": 5,
        "tool_calls_made": 0, "active_goal": "目标A",
    }
    loop_context_2 = {
        "novel_id": 1, "turn_count": 2, "max_iterations": 5,
        "tool_calls_made": 3, "active_goal": "目标B",
    }

    # 实现使用局部 import: from app.core.context_hash_freezer import get_context_hash_freezer
    with patch('app.core.context_hash_freezer.get_context_hash_freezer', return_value=mock_freezer):
        with patch('app.core.database.get_standalone_db', return_value=mock_db):
            with patch('app.core.frontend_state_cache.frontend_state_cache.build_frontend_context_block', return_value=""):
                messages_1 = await assembler.assemble_all(1, [], loop_context_1, [])
                messages_2 = await assembler.assemble_all(1, [], loop_context_2, [])

    # 层 1 完全一致
    assert messages_1[0]["content"] == messages_2[0]["content"]
    # 层 2 完全一致
    assert messages_1[1]["content"] == messages_2[1]["content"]
    # 层 4 不同（动态变量变了）
    assert messages_1[-1]["content"] != messages_2[-1]["content"]

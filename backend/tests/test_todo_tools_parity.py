import pytest
from app.core.todo_tools import todo_write, todo_read


@pytest.mark.asyncio
async def test_dsh_native_contract_content_and_counts():
    session_id = "test-dsh-parity-1"
    # DSH 原生传入契约：使用 content 与 status
    input_todos = [
        {"content": "分析剧情伏笔", "status": "completed"},
        {"content": "重构第三章冲突", "status": "in_progress"},
        {"content": "审查角色情感弧线", "status": "pending"},
    ]
    res = await todo_write(todos=input_todos, session_id=session_id)
    assert res["success"] is True
    assert res["count"] == 3
    assert res["counts"]["completed"] == 1
    assert res["counts"]["inProgress"] == 1
    assert res["counts"]["pending"] == 1

    # 检查返回项中既有 content 又有 title
    for item in res["todos"]:
        assert "content" in item
        assert "title" in item
        assert item["content"] == item["title"]

    # 验证 todo_read 也具备 content 和 counts
    read_res = await todo_read(session_id=session_id)
    assert read_res["success"] is True
    assert read_res["count"] == 3
    assert read_res["counts"]["completed"] == 1
    assert read_res["counts"]["inProgress"] == 1
    assert read_res["counts"]["pending"] == 1
    for item in read_res["todos"]:
        assert "content" in item
        assert "title" in item


@pytest.mark.asyncio
async def test_legacy_contract_title_compatibility():
    session_id = "test-legacy-parity-2"
    # 旧契约：使用 title
    input_todos = [
        {"title": "旧版待办任务A", "status": "pending"},
        {"title": "旧版待办任务B", "status": "completed"},
    ]
    res = await todo_write(todos=input_todos, session_id=session_id)
    assert res["success"] is True
    assert res["count"] == 2
    assert res["counts"]["pending"] == 1
    assert res["counts"]["completed"] == 1
    assert res["todos"][0]["content"] == "旧版待办任务A"
    assert res["todos"][0]["title"] == "旧版待办任务A"

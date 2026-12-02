# backend/tests/test_trust_dialog.py
import pytest
import asyncio
from app.core.trust_dialog import TrustDialogManager, DialogState, trust_dialog_manager
from app.core.diff_generator import generate_diff


@pytest.mark.asyncio
async def test_request_and_accept():
    """测试请求审批后用户采纳"""
    mgr = TrustDialogManager()
    diff = generate_diff("old\n", "new\n", "测试")

    # 启动审批请求（非阻塞）
    task = asyncio.create_task(mgr.request_approval(diff, broadcast_fn=None))
    await asyncio.sleep(0.1)  # 等待 Future 注册

    # 模拟用户采纳
    dialog_id = list(mgr._pending.keys())[0]
    mgr.resolve(dialog_id, DialogState.ACCEPTED)

    result = await task
    assert result.state == DialogState.ACCEPTED


@pytest.mark.asyncio
async def test_request_and_reject():
    """测试请求审批后用户拒绝"""
    mgr = TrustDialogManager()
    diff = generate_diff("old\n", "new\n", "测试")

    task = asyncio.create_task(mgr.request_approval(diff, broadcast_fn=None))
    await asyncio.sleep(0.1)

    dialog_id = list(mgr._pending.keys())[0]
    mgr.resolve(dialog_id, DialogState.REJECTED)

    result = await task
    assert result.state == DialogState.REJECTED


@pytest.mark.asyncio
async def test_partial_apply():
    """测试局部应用"""
    mgr = TrustDialogManager()
    diff = generate_diff("line1\nline2\nline3\n", "line1\nmodified\nline3\n", "测试")

    task = asyncio.create_task(mgr.request_approval(diff, broadcast_fn=None))
    await asyncio.sleep(0.1)

    dialog_id = list(mgr._pending.keys())[0]
    mgr.resolve(dialog_id, DialogState.PARTIAL, applied_hunks=[1])

    result = await task
    assert result.state == DialogState.PARTIAL
    assert result.applied_hunks == [1]

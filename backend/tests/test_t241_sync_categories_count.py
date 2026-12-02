"""
T-241 / S-24 验收测试：榜单同步触发接口 /sync/now totalCategories 告别硬编码 0。

验证点：
1. get_platform_total_categories("fanqie") 准确统计全量分类数（当前番茄榜单结构下为 74）；
2. POST /ranking/sync/now 响应中的 totalCategories 如实返回真实分类总数，不再硬编码 0；
3. ranking_scheduler.sync_progress["total"] 启动即为真实总分类数，防止轮询进度首秒 0/0 导致闪烁与判据误报；
4. 任务冲突拒绝（is_running=True）时，totalCategories 依然准确返回，不退化为 0。
"""
import pytest
from starlette.background import BackgroundTasks
from app.services.ranking_scheduler import ranking_scheduler, get_platform_total_categories
from app.api.ranking import trigger_sync_now


def test_get_platform_total_categories_fanqie():
    total = get_platform_total_categories("fanqie")
    assert total == 74, f"番茄榜单分类总数预期为 74，实际为 {total}"


@pytest.mark.asyncio
async def test_trigger_sync_now_returns_real_total_categories():
    # 保证初始状态不在运行中
    ranking_scheduler.is_running = False
    
    bg = BackgroundTasks()
    resp = await trigger_sync_now(
        platform="fanqie",
        priority_category=None,
        background_tasks=bg,
    )
    
    assert resp.success is True
    assert resp.totalCategories == 74
    assert ranking_scheduler.sync_progress["total"] == 74
    assert ranking_scheduler.is_running is True

    # 还原状态
    ranking_scheduler.is_running = False


@pytest.mark.asyncio
async def test_trigger_sync_now_when_running_preserves_total_categories():
    # 模拟正在运行
    ranking_scheduler.is_running = True

    bg = BackgroundTasks()
    resp = await trigger_sync_now(
        platform="fanqie",
        priority_category=None,
        background_tasks=bg,
    )

    assert resp.success is False
    assert "已有同步任务正在运行" in resp.message
    assert resp.totalCategories == 74

    # 还原状态
    ranking_scheduler.is_running = False

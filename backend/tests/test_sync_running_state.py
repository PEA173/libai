import pytest
import asyncio
from unittest.mock import AsyncMock, patch
from app.services.ranking_scheduler import RankingScheduler
import app.api.ranking as ranking_api

@pytest.mark.asyncio
async def test_sync_all_categories_from_background_task_preserves_running_state():
    """
    测试当后台任务已锁定 is_running=True 时，
    sync_all_categories 传入 from_background_task=True 能够顺利执行，
    且不会在内部提前释放 is_running（由后台任务的最外层 finally 统一释放）。
    """
    scheduler = RankingScheduler()
    # 模拟 trigger_sync_now 设置 is_running = True
    scheduler.is_running = True
    
    with patch.object(scheduler, '_needs_sync', new=AsyncMock(return_value=False)), \
         patch('app.services.ranking_service.RankingService.finalize_sync', new=AsyncMock(return_value={"books_count": 10, "next_sync_at": "2026-11-06T12:00:00", "error": None})), \
         patch('app.services.ranking_service.RankingService.clear_old_data', new=AsyncMock(return_value={"books_deleted": 0, "snapshots_deleted": 0})), \
         patch('app.services.ranking_service.RankingService.snapshot_coverage', new=AsyncMock(return_value={"expected": 1, "covered": 1, "missing": []})):
         
        result = await scheduler.sync_all_categories(
            platform="fanqie",
            fast_mode=True,
            incremental=True,
            from_background_task=True,
        )
        assert result.get("success") is True
        # 核心断言：from_background_task=True 时，sync_all_categories 不释放 is_running
        assert scheduler.is_running is True

@pytest.mark.asyncio
async def test_sync_all_categories_direct_call_manages_its_own_running_state():
    """
    直接调用（如 cron 调度器）时，sync_all_categories 自己负责设置和释放 is_running。
    """
    scheduler = RankingScheduler()
    assert scheduler.is_running is False
    
    with patch.object(scheduler, '_needs_sync', new=AsyncMock(return_value=False)), \
         patch('app.services.ranking_service.RankingService.finalize_sync', new=AsyncMock(return_value={"books_count": 10, "next_sync_at": "2026-11-06T12:00:00", "error": None})), \
         patch('app.services.ranking_service.RankingService.clear_old_data', new=AsyncMock(return_value={"books_deleted": 0, "snapshots_deleted": 0})), \
         patch('app.services.ranking_service.RankingService.snapshot_coverage', new=AsyncMock(return_value={"expected": 1, "covered": 1, "missing": []})):
         
        result = await scheduler.sync_all_categories(
            platform="fanqie",
            fast_mode=True,
            incremental=True,
            from_background_task=False,
        )
        assert result.get("success") is True
        # 直接调用结束后，is_running 恢复为 False
        assert scheduler.is_running is False

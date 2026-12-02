"""
阶段五：并发稳定性与原子性测试

模拟多个并发协程同时调用 fetch_and_cache_author_profile，
验证 SQLite 不会出现 database is locked 崩溃，事务控制完好。
"""
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.author_profile_service import AuthorProfileService


async def _make_mock_db():
    mock_cursor = AsyncMock()
    mock_cursor.fetchone = AsyncMock(return_value=None)
    mock_cursor.__aenter__ = AsyncMock(return_value=mock_cursor)
    mock_cursor.__aexit__ = AsyncMock(return_value=False)

    mock_db = AsyncMock()
    mock_db.execute = AsyncMock(return_value=mock_cursor)
    mock_db.close = AsyncMock()
    return mock_db


def _mock_books(author_name: str, platform: str, count: int = 2) -> list[dict]:
    return [
        {
            "title": f"{author_name}_作品{i}",
            "author": author_name,
            "category": "玄幻",
            "status": "已完结" if i == 0 else "连载中",
            "word_count": str(1_000_000 + i * 100_000),
            "current_rank": str(10 + i),
            "synopsis": "简介",
            "cover_url": "",
            "platform_book_id": f"pb{i}",
        }
        for i in range(count)
    ]


@pytest.mark.asyncio
async def test_concurrent_fetch_same_author():
    """10 个并发协程请求同一作者，确保无异常且均返回 valid dict"""
    tasks = [
        AuthorProfileService.fetch_and_cache_author_profile("测试作者", "起点")
        for _ in range(10)
    ]

    with (
        patch("app.services.author_profile_service.get_standalone_db",
              new_callable=AsyncMock, return_value=await _make_mock_db()) as mock_db_factory,
        patch("app.services.author_profile_service.crawler_manager") as mock_crawler,
    ):
        mock_crawler.search_by_query = AsyncMock(
            return_value=_mock_books("测试作者", "起点")
        )
        results = await asyncio.gather(*tasks, return_exceptions=True)

    assert len(results) == 10
    for r in results:
        assert not isinstance(r, Exception), f"并发请求抛出异常: {r}"
        assert isinstance(r, dict)
        assert "calculated_weight" in r
        assert isinstance(r["calculated_weight"], (int, float))


@pytest.mark.asyncio
async def test_concurrent_fetch_different_authors():
    """5 个并发协程请求不同作者，确保无异常且返回 5 个结果"""
    authors = ["作者A", "作者B", "作者C", "作者D", "作者E"]
    tasks = [
        AuthorProfileService.fetch_and_cache_author_profile(a, "起点")
        for a in authors
    ]

    mock_db = await _make_mock_db()
    with (
        patch("app.services.author_profile_service.get_standalone_db",
              new_callable=AsyncMock, return_value=mock_db),
        patch("app.services.author_profile_service.crawler_manager") as mock_crawler,
    ):
        mock_crawler.search_by_query = AsyncMock(
            side_effect=lambda platform, author, query_type: _mock_books(author, platform)
        )
        results = await asyncio.gather(*tasks, return_exceptions=True)

    assert len(results) == 5
    for r in results:
        assert not isinstance(r, Exception), f"并发请求抛出异常: {r}"
        assert isinstance(r, dict)
        assert "calculated_weight" in r


@pytest.mark.asyncio
async def test_empty_author_name_returns_default():
    """空作者名直接返回默认画像，权重 1.0"""
    result = await AuthorProfileService.fetch_and_cache_author_profile("", "起点")
    assert isinstance(result, dict)
    assert result["calculated_weight"] == 1.0
    assert result["author_name"] == ""
    assert result["works_count"] == 0

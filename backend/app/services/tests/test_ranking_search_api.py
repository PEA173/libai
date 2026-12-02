"""
双轨搜索 API 冒烟测试

验证 /api/v1/ranking/search 端点：
- 正常返回 results 列表 + author_metadata
- calculated_weight 在 [1.0, 10.0] 区间内
- 缺少 query 参数返回 422
- 无结果时返回空列表
"""
import pytest
from unittest.mock import AsyncMock, patch
from httpx import AsyncClient, ASGITransport
from fastapi import FastAPI

from app.main import app
from app.api.v1.ranking_search import router

# 无全局异常拦截器的测试 App，用于精确验证路由层验证行为
_test_app = FastAPI()
_test_app.include_router(router, prefix="/api/v1")


@pytest.mark.asyncio
async def test_search_ranking_books_success():
    mock_books = [
        {
            "title": "斗破苍穹",
            "author": "天蚕土豆",
            "platform_book_id": "fanqie_123",
            "status": "连载中",
            "word_count": 5000000,
            "current_rank": 5,
            "category": "玄幻",
            "cover_url": "https://example.com/cover.jpg",
            "synopsis": "少年萧炎的故事",
        }
    ]
    mock_profile = {
        "author_name": "天蚕土豆",
        "platform": "fanqie",
        "calculated_weight": 8.52,
    }

    with patch("app.api.v1.ranking_search.crawler_manager") as mock_crawler, \
         patch("app.api.v1.ranking_search.AuthorProfileService") as mock_svc:
        mock_crawler.search_by_query = AsyncMock(return_value=mock_books)
        mock_svc.fetch_and_cache_author_profile = AsyncMock(return_value=mock_profile)

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get(
                "/api/v1/ranking/search",
                params={"query": "天蚕土豆", "platform": "fanqie"},
            )

        assert resp.status_code == 200
        data = resp.json()
        assert data["success"] is True
        assert len(data["results"]) == 1
        assert data["results"][0]["author"] == "天蚕土豆"

        meta = data["author_metadata"]["天蚕土豆"]
        assert "calculated_weight" in meta
        assert meta["calculated_weight"] == 8.52
        assert 1.0 <= meta["calculated_weight"] <= 10.0


@pytest.mark.asyncio
async def test_search_empty_query():
    transport = ASGITransport(app=_test_app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/api/v1/ranking/search")
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_search_no_results():
    with patch("app.api.v1.ranking_search.crawler_manager") as mock_crawler, \
         patch("app.api.v1.ranking_search.AuthorProfileService") as mock_svc:
        mock_crawler.search_by_query = AsyncMock(return_value=[])
        mock_svc.fetch_and_cache_author_profile = AsyncMock(return_value={})

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get(
                "/api/v1/ranking/search",
                params={"query": "不存在的书", "platform": "fanqie"},
            )

        assert resp.status_code == 200
        data = resp.json()
        assert data["success"] is True
        assert data["results"] == []
        assert data["author_metadata"] == {}

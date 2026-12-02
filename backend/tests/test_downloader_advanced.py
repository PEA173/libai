"""
test_downloader_advanced.py - 验证番茄下载高级功能与工作台书架导入
"""

import os
import pytest
import httpx
from app.services.fanqie_app_client import fanqie_app_client
from app.core.database import get_standalone_db


@pytest.mark.asyncio
async def test_import_to_bookshelf():
    """验证将番茄小说一键导入至主工作台书架与章节库"""
    async with httpx.AsyncClient(base_url="http://127.0.0.1:8000", trust_env=False, timeout=30.0) as client:
        # 使用真实离线书籍 7394785891752889369
        resp = await client.post(
            "/api/v1/downloader/library/novel/7394785891752889369/import-to-bookshelf",
            json={
                "title": "弃星生存：相同垃圾合成全新装备",
                "author": "王自律",
            }
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data.get("success") is True
        assert "弃星生存" in data.get("title", "")
        target_novel_id = data.get("novel_id")
        assert target_novel_id is not None
        assert data.get("total_chapters") > 0

        # 通过主工作台 API 校验该作品与章节是否已正式上架至书架
        list_resp = await client.get("/api/novel/list")
        assert list_resp.status_code == 200
        novels = list_resp.json().get("data", {}).get("novels", [])
        matched = [n for n in novels if n.get("id") == target_novel_id or "弃星生存" in n.get("title", "")]
        assert len(matched) > 0, "导入的小说未在主工作台书架列表中找到"
        assert matched[0].get("chapter_count", 0) > 0


@pytest.mark.asyncio
async def test_open_folder_endpoint(tmp_path):
    """验证打开文件夹接口"""
    async with httpx.AsyncClient(base_url="http://127.0.0.1:8000", trust_env=False, timeout=10.0) as client:
        resp = await client.post(
            "/api/v1/downloader/preferences/open-folder",
            json={"folder_path": str(tmp_path)}
        )
        assert resp.status_code == 200
        assert resp.json().get("success") is True


@pytest.mark.asyncio
async def test_list_offline_books_and_batch_import():
    """验证宿主机离线书库扫描与批量导入接口"""
    async with httpx.AsyncClient(base_url="http://127.0.0.1:8000", trust_env=False, timeout=40.0) as client:
        # 1. 扫描离线书库
        resp = await client.get("/api/v1/downloader/library/offline-books")
        assert resp.status_code == 200
        data = resp.json()
        assert data.get("total", 0) >= 2
        books = data.get("books", [])
        book_ids = [b["book_id"] for b in books]
        assert "7143038691944959011" in book_ids  # 十日终焉
        assert "7394785891752889369" in book_ids  # 弃星生存

        # 2. 批量导入
        b_resp = await client.post(
            "/api/v1/downloader/library/offline-books/batch-import",
            json={"book_ids": ["7143038691944959011"]}
        )
        assert b_resp.status_code == 200
        b_data = b_resp.json()
        assert b_data.get("success") is True
        assert b_data.get("imported_count") >= 1



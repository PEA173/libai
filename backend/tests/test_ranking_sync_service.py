"""test_ranking_sync_service.py — 多平台同步服务自动化测试。

测试覆盖：
1. sync_source_list 调度适配器，成功落库并返回结构化数据；
2. 幂等性：同一天同榜单重复同步不报错，数据干净替换，库中无重复行；
3. sync_all_active_sources 批量调度多平台，单榜失败不阻塞其余榜单；
4. 未知平台 / 未登记 list_key 抛 SyncError（fail closed）。
"""

import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.ranking_sources import jjwxc, qimao  # noqa: E402
from app.services.ranking_sources.sync_service import (  # noqa: E402
    SyncError,
    sync_all_active_sources,
    sync_source_list,
)

FIXTURE_DIR = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "ranking_sources"


@pytest.mark.asyncio
async def test_unknown_platform_raises_sync_error():
    with pytest.raises(SyncError, match="未登记平台"):
        await sync_source_list("unknown_xyz", "hot_date")


@pytest.mark.asyncio
async def test_unknown_list_key_raises_sync_error():
    with pytest.raises(SyncError, match="未登记榜单元型"):
        await sync_source_list("qimao", "non_existent_key")


@pytest.mark.asyncio
async def test_sync_source_list_idempotent(tmp_path, monkeypatch):
    # 使用独立临时库与真实 fixture 离线测试入库和幂等逻辑，避免外网抖动
    db_file = tmp_path / "test_crawler.db"
    status_file = tmp_path / "status.json"
    monkeypatch.setattr("app.services.ranking_sources.sync_service.CRAWLER_DB_PATH", db_file)
    monkeypatch.setattr("app.services.ranking_sources.status._status_path", lambda: status_file)

    qimao_html = (FIXTURE_DIR / "qimao" / "hot_date_male.html").read_text(encoding="utf-8")
    qimao_books = qimao.parse_fixture(qimao_html)
    monkeypatch.setattr(qimao, "fetch_list", lambda lk, g="male": qimao_books)

    res1 = await sync_source_list("qimao", "hot_date", "male")
    assert res1["success"] is True
    assert res1["inserted"] == len(qimao_books)
    assert res1["platform"] == "qimao"

    # 重复同步，验证幂等替换而非重复累加
    res2 = await sync_source_list("qimao", "hot_date", "male")
    assert res2["success"] is True
    assert res2["inserted"] == len(qimao_books)

    con = sqlite3.connect(str(db_file))
    snap_cnt = con.execute("SELECT COUNT(*) FROM daily_ranking_snapshots").fetchone()[0]
    book_cnt = con.execute("SELECT COUNT(*) FROM ranking_books").fetchone()[0]
    con.close()
    assert snap_cnt == len(qimao_books)
    assert book_cnt == len(qimao_books)


@pytest.mark.asyncio
async def test_sync_all_active_sources_resilient(tmp_path, monkeypatch):
    db_file = tmp_path / "test_all.db"
    status_file = tmp_path / "status_all.json"
    monkeypatch.setattr("app.services.ranking_sources.sync_service.CRAWLER_DB_PATH", db_file)
    monkeypatch.setattr("app.services.ranking_sources.status._status_path", lambda: status_file)

    qimao_books = qimao.parse_fixture((FIXTURE_DIR / "qimao" / "hot_date_male.html").read_text(encoding="utf-8"))
    jjwxc_books = jjwxc.parse_fixture((FIXTURE_DIR / "jjwxc" / "totalpoints_female.html").read_text(encoding="utf-8"))

    # 模拟七猫正常、晋江其中一个榜报错，验证部分失败不拖垮全局
    monkeypatch.setattr(qimao, "fetch_list", lambda lk, g="male": qimao_books)

    def _jjwxc_mock(lk):
        if lk == "qianzi":
            raise jjwxc.AdapterError("模拟单榜超时")
        return jjwxc_books

    monkeypatch.setattr(jjwxc, "fetch_list", _jjwxc_mock)

    summary = await sync_all_active_sources()
    assert summary["total"] == 6
    assert summary["success_count"] == 5
    assert summary["fail_count"] == 1
    assert summary["success"] is False

    con = sqlite3.connect(str(db_file))
    platforms = {r[0] for r in con.execute("SELECT DISTINCT platform FROM daily_ranking_snapshots").fetchall()}
    con.close()
    assert platforms == {"qimao", "jjwxc"}

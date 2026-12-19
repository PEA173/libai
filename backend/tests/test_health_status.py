"""Regression tests for the lightweight health-status response."""
import sqlite3
from pathlib import Path
from types import SimpleNamespace

from unittest.mock import AsyncMock

import pytest

from app.api import health as health_mod
from app.services.health_state import assess_cache, assess_local_engine, local_engine_intent


class _FakeRedis:
    def ping(self):
        return True

    def info(self, section):
        return {"used_memory_human": "1M"}


def _make_db(path: Path, table: str, rows: int) -> None:
    connection = sqlite3.connect(path)
    try:
        connection.execute(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY)")
        connection.executemany(
            f"INSERT INTO {table}(id) VALUES (?)",
            [(i,) for i in range(1, rows + 1)],
        )
        connection.commit()
    finally:
        connection.close()


@pytest.fixture
def _health_paths(tmp_path, monkeypatch):
    app_db = tmp_path / "app.db"
    crawler_db = tmp_path / "crawler.db"
    _make_db(app_db, "app_items", 3)
    _make_db(crawler_db, "rank_items", 2)

    monkeypatch.setattr(health_mod, "DATABASE_PATH", app_db)
    monkeypatch.setattr(health_mod, "CRAWLER_DB_PATH", crawler_db)
    monkeypatch.setattr(health_mod, "is_test_environment", lambda: False)
    monkeypatch.setattr(health_mod.redis, "from_url", lambda *args, **kwargs: _FakeRedis())
    monkeypatch.setattr(
        "app.services.health_state.get_cache_state",
        AsyncMock(return_value=assess_cache(
            ping_ok=False, port_open=False, explicit_external=False, in_process_ok=True)),
    )
    monkeypatch.setattr(
        "app.services.health_state.get_local_engine_state",
        AsyncMock(return_value=assess_local_engine(
            responding=False, binary_installed=True,
            intent=local_engine_intent({"models": []}, 0))),
    )
    monkeypatch.setattr(
        health_mod.shutil,
        "disk_usage",
        lambda _path: SimpleNamespace(total=100, used=40, free=60),
    )
    monkeypatch.setattr(health_mod, "_health_status_cache", None)
    monkeypatch.setattr(health_mod, "_health_status_cache_time", 0.0)
    return app_db, crawler_db


@pytest.mark.asyncio
async def test_default_health_status_skips_expensive_exact_row_counts(_health_paths):
    result = await health_mod.health_status()

    assert result["success"] is True
    assert "app_items" in result["data"]["app_db"]["tables"]
    assert "rank_items" in result["data"]["crawler_db"]["tables"]
    assert "row_counts" not in result["data"]["app_db"]
    assert "row_counts" not in result["data"]["crawler_db"]
    # 与健康诊断同真源：进程内缓存正常、未启用本地模型（云端正常），均不算问题
    assert result["data"]["cache"]["label"] == "进程内缓存（正常）"
    assert result["data"]["cache"]["is_problem"] is False
    assert result["data"]["local_engine"]["state"] == "installed_not_running"
    assert "云端正常" in result["data"]["local_engine"]["label"]
    assert result["data"]["local_engine"]["is_problem"] is False
    # 模型真状态随状态端点透出：0 模型报未安装，不报就绪
    assert result["data"]["local_engine"]["model_state"] == "no_model"
    assert result["data"]["local_engine"]["model_label"] == "未安装本地模型"
    assert result["data"]["local_engine"]["model_tone"] == "neutral"
    assert result["data"]["local_engine"]["installed_count"] == 0


@pytest.mark.asyncio
async def test_explicit_row_counts_are_correct_and_do_not_pollute_default_cache(_health_paths):
    default_result = await health_mod.health_status()
    counted_result = await health_mod.health_status(include_row_counts=True)
    default_again = await health_mod.health_status()

    assert counted_result["data"]["app_db"]["row_counts"]["app_items"] == 3
    assert counted_result["data"]["crawler_db"]["row_counts"]["rank_items"] == 2
    assert "row_counts" not in default_result["data"]["app_db"]
    assert "row_counts" not in default_again["data"]["app_db"]
    assert default_again is default_result

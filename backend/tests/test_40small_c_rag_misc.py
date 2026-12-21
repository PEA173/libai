# -*- coding: utf-8 -*-
"""40簇小体量批·线C：RAG开关门禁 / 数据库维护诚实 / 连写取消 /
精选记忆删除清注册表 / 连接器改挂同步绑定归属。"""
from datetime import datetime, timedelta

import aiosqlite
import pytest


@pytest.mark.asyncio
async def test_db_maintenance_dry_run_and_honest_success():
    from app.services.database_maintenance_service import DatabaseMaintenanceService

    async with aiosqlite.connect(":memory:") as db:
        await db.execute(
            "CREATE TABLE cloud_usage_logs (id INTEGER PRIMARY KEY, timestamp TEXT)")
        await db.execute(
            "CREATE TABLE chapters (id INTEGER PRIMARY KEY, content TEXT)")
        old = (datetime.now() - timedelta(days=45)).isoformat()
        await db.execute("INSERT INTO cloud_usage_logs (timestamp) VALUES (?)", (old,))
        await db.execute("INSERT INTO chapters (content) VALUES ('正文不能删')")
        await db.commit()

        preview = await DatabaseMaintenanceService.run_full_maintenance(
            db, retention_days=30, vacuum=True, dry_run=True)
        assert preview["success"] is True
        assert preview["dry_run"] is True
        assert preview["rotate_stats"]["total_deleted"] == 1
        assert preview["vacuum_stats"] is None
        async with db.execute("SELECT COUNT(*) FROM cloud_usage_logs") as c:
            assert (await c.fetchone())[0] == 1  # 预演不删

        done = await DatabaseMaintenanceService.run_full_maintenance(
            db, retention_days=30, vacuum=True, dry_run=False)
        assert done["success"] is True
        assert done["rotate_stats"]["total_deleted"] == 1
        async with db.execute("SELECT content FROM chapters") as c:
            assert (await c.fetchone())[0] == "正文不能删"


@pytest.mark.asyncio
async def test_db_maintenance_table_error_not_fake_success():
    from app.services.database_maintenance_service import DatabaseMaintenanceService

    async with aiosqlite.connect(":memory:") as db:
        # 表存在但缺时间列 → 清理报错，success 必须为 False
        await db.execute("CREATE TABLE cloud_usage_logs (id INTEGER PRIMARY KEY)")
        await db.commit()
        res = await DatabaseMaintenanceService.run_full_maintenance(
            db, retention_days=30, vacuum=False)
        assert res["success"] is False
        assert "cloud_usage_logs" in res["table_errors"]


@pytest.fixture
def temp_db(tmp_path, monkeypatch):
    db_path = tmp_path / "bw.db"

    async def _connect(*_args, **_kwargs):
        db = await aiosqlite.connect(str(db_path))
        db.row_factory = aiosqlite.Row
        return db

    monkeypatch.setattr("app.core.database.get_standalone_db", _connect)
    return db_path


@pytest.mark.asyncio
async def test_batch_cancel_running_then_no_resume(temp_db, monkeypatch):
    from app.services.batch_writer_service import BatchWriterService

    svc = BatchWriterService()

    async def _noop(_state):
        return None

    monkeypatch.setattr(svc, "_run_loop", _noop)
    view = await svc.start_batch_write_async(novel_id="n1", chapter_count=3)
    task_id = view["task_id"]

    cancelled = await svc.cancel_task(task_id)
    assert cancelled["status"] == "cancelling"

    # 进程重启对账：cancelling 无 runner → cancelled（不是 interrupted）
    svc._runners.clear()
    listed = await svc.list_tasks("n1")
    assert listed[0]["status"] == "cancelled"
    assert listed[0]["can_resume"] is False

    resumed = await svc.resume_task(task_id)
    assert resumed["status"] == "cancelled"  # 取消后不可恢复


@pytest.mark.asyncio
async def test_batch_cancel_paused_immediate(temp_db, monkeypatch):
    from app.services.batch_writer_service import BatchWriterService

    svc = BatchWriterService()
    state = {
        "task_id": "bw_test1", "novel_id": "n1", "novel_title": "书",
        "status": "paused", "total_chapters": 3, "completed_chapters": 1,
        "logs": [], "memories": [], "created_at": "2026-01-01",
        "updated_at": "2026-01-01",
    }
    svc._tasks["bw_test1"] = state
    await svc._persist(state)
    cancelled = await svc.cancel_task("bw_test1")
    assert cancelled["status"] == "cancelled"
    assert await svc.cancel_task("bw_missing") is None


def test_curated_delete_clears_registry(tmp_path):
    from app.core import curated_memory as cm
    from app.core import memory_registry as reg

    db = tmp_path / "mem.db"
    entry_id = cm.remember(
        "偏好", "喜欢短句", source="explicit", db_path=db)
    reg.register(
        kind="curated", scope_key="global", topic_key="偏好", title="偏好",
        excerpt="喜欢短句", status="active", source_type="curated_memory",
        source_ref=str(entry_id), db_path=db)
    assert len(reg.list_records(db_path=db)) == 1

    assert cm.delete_entry(str(entry_id), db_path=db) is True
    assert reg.delete_by_source_ref(str(entry_id), db_path=db) == 1
    assert reg.list_records(db_path=db) == []


def test_connector_reassign_updates_binding_scope(tmp_path):
    from app.core.connectors.base import ConnectorStore
    from app.core.connectors.obsidian import ObsidianConnector

    vault = tmp_path / "vault"
    vault.mkdir()
    store = ConnectorStore(db_path=tmp_path / "conn.db")
    binding = store.upsert_binding(
        connector_id="obsidian", root_path=str(vault),
        scope_key="project:p1", direction="bidirectional", label="旧项目")
    conn = ObsidianConnector(binding, db_path=tmp_path / "conn.db")
    res = conn.reassign_scope("project:p1", "novel:42", label="新书")
    assert res["ok"] is True
    assert res["binding_updated"] == 1
    rows = store.list_bindings()
    assert rows[0]["scope_key"] == "novel:42"
    # 全局归属不参与改挂，明示失败
    bad = conn.reassign_scope("global", "novel:42")
    assert bad["ok"] is False
    assert bad["reason"] == "invalid_scope_pair"


@pytest.mark.asyncio
async def test_rag_switch_default_off_and_gates(tmp_path, monkeypatch):
    """默认关（保持现行为）；关时 assistant 长记忆不查不注入。"""
    from app.reader_v2.services import rag_config
    from app.services import assistant_context

    # 默认值常量即现行为
    assert rag_config._DEFAULT_ENABLED is False

    async def _off():
        return False

    monkeypatch.setattr(
        "app.reader_v2.services.rag_config.is_rag_enabled", _off)
    block, sources = await assistant_context.recall_novel_memory_block(
        "42", "主角现在在哪")
    assert block == ""
    assert sources == []

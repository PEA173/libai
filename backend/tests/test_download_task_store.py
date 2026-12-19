"""下载中心任务表：清除只清已结束、对账标中断、平台不猜。"""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest

from app.services import download_task_store as store


@pytest.fixture(autouse=True)
def tmp_db(tmp_path, monkeypatch):
    monkeypatch.setenv("DOWNLOAD_TASKS_DB_PATH", str(tmp_path / "tasks.db"))
    store._schema_ready_for = None
    store._last_write_at.clear()
    yield
    store._schema_ready_for = None


def test_clear_finished_keeps_active():
    store.record_task(kind="novel", ref_id="1", title="进行中", status="downloading", percent=40)
    store.record_task(kind="novel", ref_id="2", title="已完成", status="completed", percent=100)
    store.record_task(kind="model", ref_id="m.gguf", title="失败模型", status="failed")
    store.record_task(kind="export", ref_id="/tmp/a.txt", title="导出", status="completed")
    removed = store.clear_finished()
    assert removed == 3
    rows = store.list_tasks()
    assert [r["ref_id"] for r in rows] == ["1"]
    assert rows[0]["status"] == "downloading"


def test_delete_active_refused():
    store.record_task(kind="novel", ref_id="9", status="analyzing")
    assert store.delete_task("novel", "9") is False
    assert store.get_task("novel", "9") is not None
    store.record_task(kind="novel", ref_id="9", status="cancelled")
    assert store.delete_task("novel", "9") is True
    assert store.get_task("novel", "9") is None


def test_reconcile_marks_stale_active_interrupted(monkeypatch):
    # 模拟旧进程遗留：updated_at 早于本进程启动
    store.record_task(kind="novel", ref_id="old", title="旧任务", status="downloading", percent=30)
    conn = store._connect()
    conn.execute(
        "UPDATE download_tasks SET updated_at = ? WHERE task_key = 'novel:old'",
        (store._PROCESS_STARTED_AT - 3600,),
    )
    conn.commit()
    conn.close()
    # 本进程新登记的进行中不受影响
    store.record_task(kind="novel", ref_id="new", title="新任务", status="downloading")
    n = store.reconcile_interrupted(active_keys=set())
    assert n == 1
    assert store.get_task("novel", "old")["status"] == "interrupted"
    assert store.get_task("novel", "new")["status"] == "downloading"
    # 中断属于已结束，可被清除历史清掉；进行中仍在
    assert store.clear_finished() == 1
    assert store.get_task("novel", "new") is not None


def test_reconcile_respects_active_keys(monkeypatch):
    store.record_task(kind="novel", ref_id="live", status="downloading")
    conn = store._connect()
    conn.execute(
        "UPDATE download_tasks SET updated_at = ? WHERE task_key = 'novel:live'",
        (store._PROCESS_STARTED_AT - 3600,),
    )
    conn.commit()
    conn.close()
    assert store.reconcile_interrupted(active_keys={"novel:live"}) == 0
    assert store.get_task("novel", "live")["status"] == "downloading"


def test_platform_parsing_no_guessing():
    assert store.platform_from_book_id("qidian_123") == "qidian"
    assert store.platform_from_book_id("jjwxc_456") == "jjwxc"
    assert store.platform_from_book_id("fanqie_789") == "fanqie"
    assert store.platform_from_book_id("7143038691944959011") == ""  # 裸 id 不猜番茄
    assert store.progress_key_for("fanqie_789") == "789"
    assert store.progress_key_for("qidian_123") == "qidian_123"  # 外部平台保留前缀
    assert store.progress_key_for("jjwxc_456") == "jjwxc_456"
    row = store.record_task(kind="novel", ref_id="qidian_123", status="downloading")
    assert row["platform"] == "qidian"
    row2 = store.record_task(kind="novel", ref_id="999", status="downloading")
    assert row2["platform"] == ""


def test_progress_update_preserves_title_and_platform():
    store.record_task(
        kind="novel", ref_id="qidian_1", title="起点书", platform="qidian",
        status="starting", dest_path="/tmp/books/起点书",
    )
    # 进度回调不知道书名/平台：空字段不抹掉
    store.record_task(kind="novel", ref_id="qidian_1", status="downloading", percent=55, current=11, total=20)
    row = store.get_task("novel", "qidian_1")
    assert row["title"] == "起点书"
    assert row["platform"] == "qidian"
    assert row["dest_path"] == "/tmp/books/起点书"
    assert row["percent"] == 55


def test_restart_after_finished_resets_finished_at():
    store.record_task(kind="novel", ref_id="5", status="completed", percent=100)
    assert store.get_task("novel", "5")["finished_at"] > 0
    store.record_task(kind="novel", ref_id="5", status="downloading", percent=0)
    row = store.get_task("novel", "5")
    assert row["status"] == "downloading"
    assert row["finished_at"] == 0


def test_plugin_update_browser_kinds_recorded():
    for kind, ref in (("plugin", "micro:demo"), ("update", "v1.lzhupd"), ("browser", "1-a.zip")):
        row = store.record_task(kind=kind, ref_id=ref, title=ref, status="completed", percent=100)
        assert row["kind"] == kind
        assert store.get_task(kind, ref)["status"] == "completed"
    kinds = {r["kind"] for r in store.list_tasks(limit=50)}
    assert {"plugin", "update", "browser"} <= kinds


def test_clear_finished_keeps_partial_for_retry():
    store.record_task(kind="novel", ref_id="partial-1", status="partial", percent=40)
    store.record_task(kind="novel", ref_id="done-1", status="completed", percent=100)
    store.record_task(kind="browser", ref_id="dl-1", status="downloading", percent=10)
    removed = store.clear_finished()
    assert removed == 1
    assert store.get_task("novel", "partial-1") is not None
    assert store.get_task("novel", "done-1") is None
    assert store.get_task("browser", "dl-1") is not None


def test_stale_browser_downloading_reconciled_interrupted():
    import time as _t

    store.record_task(kind="browser", ref_id="stale-1", status="downloading", percent=10)
    # 把 updated_at 拨到 31 分钟前模拟桌面进程已死
    import sqlite3 as _sq

    conn = _sq.connect(store._db_path())
    conn.execute(
        "UPDATE download_tasks SET updated_at = ? WHERE task_key = 'browser:stale-1'",
        (_t.time() - 1860,),
    )
    conn.commit()
    conn.close()
    store.reconcile_interrupted(set())
    assert store.get_task("browser", "stale-1")["status"] == "interrupted"

"""拆书结果持久层回归：同一本书重拆必须覆盖旧记录，且 created_at 不被重置。

`_decon_store_save` 曾只写了「保 created_at」的相关子查询，漏掉 ON CONFLICT DO UPDATE，
同一 book_id 第二次写入撞 PRIMARY KEY，异常又被 except 降成一行 WARNING —— 实测
《嘉豪》重拆跑完 1358 秒后，表里 updated_at 仍停在首次拆书的 09-22 19:58。
"""
import json
import sqlite3

import pytest

from app.api.v1 import inspiration as insp


@pytest.fixture()
def store(tmp_path, monkeypatch):
    db = tmp_path / "app.db"

    def _conn():
        conn = sqlite3.connect(str(db), timeout=10)
        conn.execute(
            "CREATE TABLE IF NOT EXISTS deconstruct_results ("
            "book_id TEXT PRIMARY KEY, name TEXT, author TEXT, category TEXT,"
            "coverage_json TEXT, genes_json TEXT, created_at TEXT, updated_at TEXT)"
        )
        conn.commit()
        return conn

    monkeypatch.setattr(insp, "_decon_store_conn", _conn)
    return db


def _row(db, book_id="bk1"):
    conn = sqlite3.connect(str(db))
    try:
        return conn.execute(
            "SELECT coverage_json, created_at, updated_at FROM deconstruct_results"
            " WHERE book_id = ?",
            (book_id,),
        ).fetchone()
    finally:
        conn.close()


def test_redeconstruct_overwrites_previous_result(store):
    insp._decon_store_save("bk1", "旧名", "作者", "分类", {"tag": "v1", "factions_analysis": []}, None)
    first_created = _row(store)[1]

    insp._decon_store_save(
        "bk1", "新名", "作者", "分类",
        {"tag": "v2", "factions_analysis": [{"name": "异闻局"}]},
        None,
    )

    cov_json, created, _updated = _row(store)
    assert json.loads(cov_json)["tag"] == "v2", "重拆结果没有覆盖旧记录"
    assert created == first_created, "created_at 被重拆覆盖，历史时间口径丢失"

    conn = sqlite3.connect(str(store))
    n_rows = conn.execute("SELECT COUNT(*) FROM deconstruct_results").fetchone()[0]
    name = conn.execute("SELECT name FROM deconstruct_results WHERE book_id='bk1'").fetchone()[0]
    conn.close()
    assert n_rows == 1, "同一本书写进了多行，读取端会拿到任意一版"
    assert name == "新名"


def test_load_returns_latest_coverage(store):
    insp._decon_store_save("bk1", "书", "作者", "分类", {"tag": "v1"}, None)
    insp._decon_store_save("bk1", "书", "作者", "分类", {"tag": "v2"}, None)

    loaded = insp._decon_store_load("bk1")
    assert loaded["coverage"]["tag"] == "v2"

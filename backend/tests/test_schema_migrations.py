"""T-047：schema 版本与迁移前快照的自测。

原则：只碰临时库，**不动 backend/data/app.db**。
"""
from __future__ import annotations

import sqlite3

import pytest

from app.core import schema_migrations as sm


def _make_db(path, tables=("novels",)):
    conn = sqlite3.connect(str(path))
    try:
        for t in tables:
            conn.execute(f"CREATE TABLE IF NOT EXISTS {t} (id TEXT PRIMARY KEY)")
        conn.commit()
    finally:
        conn.close()
    return path


def test_初始版本为0且迁移后盖章(tmp_path):
    db = _make_db(tmp_path / "app.db")
    assert sm.status(db)["current"] == 0

    res = sm.migrate(db)
    assert res.ok, res.error
    assert res.from_version == 0
    assert res.to_version == sm.LATEST_VERSION
    assert res.applied == ["1:baseline-stamp"]
    assert sm.status(db)["current"] == sm.LATEST_VERSION


def test_已是最新时幂等且不再快照(tmp_path):
    db = _make_db(tmp_path / "app.db")
    sm.migrate(db)
    first = list((tmp_path / "backups").glob("*.db"))
    assert len(first) == 1

    res = sm.migrate(db)
    assert res.ok
    assert res.applied == []
    assert res.snapshot is None, "已是最新时不该再做快照"
    assert len(list((tmp_path / "backups").glob("*.db"))) == 1


def test_迁移失败时版本不前进且快照保留(tmp_path, monkeypatch):
    db = _make_db(tmp_path / "app.db")

    def boom(conn):
        conn.execute("CREATE TABLE should_not_exist (id TEXT)")
        raise RuntimeError("模拟迁移失败")

    monkeypatch.setattr(sm, "MIGRATIONS", (sm.Migration(1, "boom", boom),))
    monkeypatch.setattr(sm, "LATEST_VERSION", 1)

    res = sm.migrate(db)
    assert not res.ok
    assert "模拟迁移失败" in (res.error or "")
    assert res.to_version == 0, "失败时版本不能前进"
    assert sm.status(db)["current"] == 0
    assert res.snapshot and (tmp_path / "backups").glob("*.db")
    conn = sqlite3.connect(str(db))
    try:
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    finally:
        conn.close()
    assert "should_not_exist" not in names, "失败的那一步必须回滚"


def test_快照只保留最近N份(tmp_path, monkeypatch):
    db = _make_db(tmp_path / "app.db")
    monkeypatch.setattr(sm, "MIGRATIONS", (sm.Migration(1, "a"), sm.Migration(2, "b"),
                                          sm.Migration(3, "c"), sm.Migration(4, "d")))
    monkeypatch.setattr(sm, "LATEST_VERSION", 4)
    # 反复"降级+迁移"，制造多份快照
    for _ in range(5):
        conn = sqlite3.connect(str(db))
        try:
            sm._set_version(conn, 0)
            conn.commit()
        finally:
            conn.close()
        sm.migrate(db, keep=3)
    snaps = list((tmp_path / "backups").glob("app-before-migrate-*.db"))
    assert len(snaps) <= 3, f"应只保留 3 份，实际 {len(snaps)}"


def test_数据库不存在时给出明确错误(tmp_path):
    res = sm.migrate(tmp_path / "nope.db")
    assert not res.ok
    assert "不存在" in (res.error or "")
    info = sm.status(tmp_path / "nope.db")
    assert info["exists"] is False

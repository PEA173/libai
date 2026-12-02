"""T-184 = T-171 阶段 1：情节记忆 / AI-Reader 数据落点搬进软件目录。

覆盖：落点跟随环境变量（a）、迁移幂等（b）、逐表 count(*) 对账（c）、
对账失败即中止并回滚且旧文件完好（d）、旧文件改名留版且内容不变（e）、
chroma collection 条数对账（f）、dry-run 零写入（g）、回滚开关（h）、
regression 由 -k "episodic or reader_v2 or memory" 覆盖（i）。
"""

import hashlib
import importlib
import os
import sqlite3
from pathlib import Path

import pytest

from app.core import episodic_memory as em
from app.core import paths as lzh_paths
from app.reader_v2.infra import config as reader_config
from scripts import migrate_data_inward as mig


# ============================================================
# 夹具
# ============================================================

def _make_episodic_db(dirpath: Path, episodes: int = 3, sessions: int = 2, notes: int = 4) -> Path:
    """构造一个"旧库"：3 张表各若干行。"""
    dirpath.mkdir(parents=True, exist_ok=True)
    path = dirpath / "episodic_memory.db"
    conn = sqlite3.connect(str(path))
    try:
        conn.execute("CREATE TABLE episodes (id TEXT PRIMARY KEY, session_id TEXT, content TEXT)")
        conn.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, title TEXT)")
        conn.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, body TEXT)")
        for i in range(episodes):
            conn.execute("INSERT INTO episodes VALUES (?,?,?)", (f"ep{i}", "s1", f"内容{i}"))
        for i in range(sessions):
            conn.execute("INSERT INTO sessions VALUES (?,?)", (f"s{i}", f"会话{i}"))
        for i in range(notes):
            conn.execute("INSERT INTO notes VALUES (?,?)", (i, f"笔记{i}"))
        conn.commit()
    finally:
        conn.close()
    return path


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _layers(tmp_path: Path) -> tuple:
    """(旧情节目录, 旧 reader 目录, 软件数据目录)"""
    legacy_episodic = tmp_path / "legacy" / ".novel_assistant"
    legacy_reader = tmp_path / "legacy" / ".ai-reader-v2"
    data_dir = tmp_path / "software" / "data"
    legacy_episodic.mkdir(parents=True, exist_ok=True)
    legacy_reader.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)
    return legacy_episodic, legacy_reader, data_dir


def _run(mig_kwargs) -> int:
    return mig.run(**mig_kwargs)


# ============================================================
# a. A1 落点改到软件目录内，跟着 LIZUI_DATA_DIR 变
# ============================================================

def test_a1_episodic_path_follows_lizui_data_dir(tmp_path, monkeypatch):
    target = tmp_path / "moved-data"
    original = os.environ.get("LIZUI_DATA_DIR")
    monkeypatch.setenv("LIZUI_DATA_DIR", str(target))
    importlib.reload(lzh_paths)  # 常量在 import 时求值 → 改道后重新解析
    try:
        assert em.default_base_dir() == str(target)
        db = em.EpisodicMemoryDB()
        assert Path(db._db_path) == target / "episodic_memory.db"
        assert Path(db._db_path).is_file()
    finally:
        if original is None:
            os.environ.pop("LIZUI_DATA_DIR", None)
        else:
            os.environ["LIZUI_DATA_DIR"] = original
        importlib.reload(lzh_paths)


def test_a2_episodic_path_reads_module_attribute_at_call_time(tmp_path, monkeypatch):
    """monkeypatch paths.DATA_DIR 即可改道 —— 证明没有 from-import 常量。"""
    monkeypatch.setattr(lzh_paths, "DATA_DIR", tmp_path / "patched")
    assert em.default_base_dir() == str(tmp_path / "patched")


def test_a3_episodic_default_is_inside_software_dir():
    base = Path(em.default_base_dir())
    assert base == Path(lzh_paths.DATA_DIR)
    assert base != Path.home() / ".novel_assistant"


# ============================================================
# b. 迁移幂等：连跑两次，第二次跳过、不覆盖
# ============================================================

def test_b_apply_twice_is_idempotent(tmp_path, capsys):
    legacy_episodic, legacy_reader, data_dir = _layers(tmp_path)
    _make_episodic_db(legacy_episodic)

    kwargs = dict(
        target="episodic",
        data_dir=data_dir,
        episodic_root=legacy_episodic,
        reader_root=legacy_reader,
        apply=True,
    )
    assert _run(kwargs) == 0
    dst = data_dir / "episodic_memory.db"
    sha_first = _sha(dst)
    mtime_first = dst.stat().st_mtime_ns
    capsys.readouterr()

    assert _run(kwargs) == 0
    out = capsys.readouterr().out
    assert "已迁移" in out and "跳过" in out
    assert _sha(dst) == sha_first
    assert dst.stat().st_mtime_ns == mtime_first, "第二次不得重写库文件"


# ============================================================
# c. 对账：3 张表逐表 count(*) 相等 + 打印对账表
# ============================================================

def test_c_reconcile_every_table_and_print_table(tmp_path, capsys):
    legacy_episodic, legacy_reader, data_dir = _layers(tmp_path)
    src = _make_episodic_db(legacy_episodic)
    src_counts = em.sqlite_table_counts(str(src))
    assert src_counts == {"episodes": 3, "sessions": 2, "notes": 4}

    rc = _run(dict(target="episodic", data_dir=data_dir, episodic_root=legacy_episodic,
                   reader_root=legacy_reader, apply=True))
    assert rc == 0

    dst_counts = em.sqlite_table_counts(str(data_dir / "episodic_memory.db"))
    assert dst_counts == src_counts

    out = capsys.readouterr().out
    assert "对账表" in out
    for table in ("episodes", "sessions", "notes"):
        assert table in out
    assert "MISMATCH" not in out


# ============================================================
# d. 对账失败要停：中止 + 回滚 + 退出码非 0 + 旧文件完好
# ============================================================

def test_d_reconcile_mismatch_aborts_and_rolls_back(tmp_path, capsys, monkeypatch):
    legacy_episodic, legacy_reader, data_dir = _layers(tmp_path)
    src = _make_episodic_db(legacy_episodic)
    sha_before = _sha(src)

    real_copy = mig.copy_sqlite

    def copy_but_lose_rows(src_path, dst_path):
        real_copy(src_path, dst_path)
        conn = sqlite3.connect(str(dst_path))
        try:
            conn.execute("DELETE FROM episodes WHERE rowid > 1")
            conn.commit()
        finally:
            conn.close()

    monkeypatch.setattr(mig, "copy_sqlite", copy_but_lose_rows)

    rc = _run(dict(target="episodic", data_dir=data_dir, episodic_root=legacy_episodic,
                   reader_root=legacy_reader, apply=True))
    assert rc == 1

    out = capsys.readouterr().out
    assert "中止" in out and "MISMATCH" in out

    # 回滚：本次写出的新副本被删掉
    assert not (data_dir / "episodic_memory.db").exists()
    # 旧文件完好：原名还在、内容一字节未变、也没有被改名留版
    assert src.exists()
    assert _sha(src) == sha_before
    assert em.sqlite_table_counts(str(src)) == {"episodes": 3, "sessions": 2, "notes": 4}
    assert not list(legacy_episodic.glob("episodic_memory.db.migrated-*"))


# ============================================================
# e. 旧文件保留：改名留一版，内容未变
# ============================================================

def test_e_old_file_retained_as_migrated_copy(tmp_path):
    legacy_episodic, legacy_reader, data_dir = _layers(tmp_path)
    src = _make_episodic_db(legacy_episodic)
    sha_before = _sha(src)

    assert _run(dict(target="episodic", data_dir=data_dir, episodic_root=legacy_episodic,
                     reader_root=legacy_reader, apply=True)) == 0

    retired = list(legacy_episodic.glob("episodic_memory.db.migrated-*"))
    assert len(retired) == 1, f"旧文件必须改名留一版，实际：{list(legacy_episodic.iterdir())}"
    assert _sha(retired[0]) == sha_before
    assert not src.exists(), "原名应已让位给留版名"
    assert (data_dir / "episodic_memory.db").is_file()


# ============================================================
# f. chroma：collection 条数对账，不等即中止
# ============================================================

def test_f_chroma_collection_count_mismatch_aborts(tmp_path, capsys, monkeypatch):
    _legacy_episodic, legacy_reader, data_dir = _layers(tmp_path)
    chroma_src = legacy_reader / "chroma"
    chroma_src.mkdir()
    (chroma_src / "chroma.sqlite3").write_bytes(b"stub")
    (chroma_src / "blob.bin").write_bytes(b"x" * 16)

    def stub_counts(path):
        path = Path(path)
        if not path.exists():
            return {}
        if path.name == "chroma":          # 源：5 条
            return {"novel_chunks": 5}
        return {"novel_chunks": 4}         # 复制后：4 条 ⇒ 必须中止

    monkeypatch.setattr(mig, "chroma_collection_counts", stub_counts)

    rc = _run(dict(target="reader", data_dir=data_dir, episodic_root=tmp_path / "none",
                   reader_root=legacy_reader, apply=True))
    assert rc == 1
    assert not (data_dir / "reader-chroma").exists(), "对账失败必须回滚向量库目录"
    assert chroma_src.is_dir() and (chroma_src / "chroma.sqlite3").exists()
    out = capsys.readouterr().out
    assert "novel_chunks" in out and "MISMATCH" in out


def test_f2_chroma_collection_count_equal_passes(tmp_path, monkeypatch):
    _legacy_episodic, legacy_reader, data_dir = _layers(tmp_path)
    chroma_src = legacy_reader / "chroma"
    chroma_src.mkdir()
    (chroma_src / "chroma.sqlite3").write_bytes(b"stub")

    monkeypatch.setattr(mig, "chroma_collection_counts",
                        lambda p: {"novel_chunks": 5} if Path(p).exists() else {})

    rc = _run(dict(target="reader", data_dir=data_dir, episodic_root=tmp_path / "none",
                   reader_root=legacy_reader, apply=True))
    assert rc == 0
    assert (data_dir / "reader-chroma").is_dir()


# ============================================================
# g. dry-run 不写任何文件
# ============================================================

def test_g_dry_run_writes_nothing(tmp_path, capsys):
    legacy_episodic, legacy_reader, data_dir = _layers(tmp_path)
    _make_episodic_db(legacy_episodic)
    (legacy_reader / "data.db").write_bytes(b"")
    (legacy_reader / "chroma").mkdir()
    (legacy_reader / "chroma" / "chroma.sqlite3").write_bytes(b"stub")
    (legacy_reader / "geonames").mkdir()
    (legacy_reader / "geonames" / "CN.txt").write_text("x", encoding="utf-8")

    before = sorted(p.name for p in data_dir.iterdir())
    assert before == []

    rc = _run(dict(target="all", data_dir=data_dir, episodic_root=legacy_episodic,
                   reader_root=legacy_reader, apply=False))
    assert rc == 0
    out = capsys.readouterr().out
    assert "DRY-RUN" in out and "将复制" in out

    assert sorted(p.name for p in data_dir.iterdir()) == before, "dry-run 目标目录零新增"
    assert (legacy_episodic / "episodic_memory.db").exists(), "dry-run 不得改名旧文件"
    assert not list(legacy_episodic.glob("*.migrated-*"))


# ============================================================
# h. 回滚开关：AI_READER_DATA_DIR 指回旧位置 ⇒ 读到旧数据
# ============================================================

def test_h_ai_reader_env_points_back_and_reads_old_data(tmp_path, monkeypatch):
    old_dir = tmp_path / "old-ai-reader"
    old_dir.mkdir()
    old_db = old_dir / "reader.db"
    conn = sqlite3.connect(str(old_db))
    try:
        conn.execute("CREATE TABLE novels (id TEXT PRIMARY KEY)")
        conn.execute("INSERT INTO novels VALUES ('n1')")
        conn.commit()
    finally:
        conn.close()

    monkeypatch.setenv("AI_READER_DATA_DIR", str(old_dir))
    assert reader_config.get_data_dir() == old_dir
    assert reader_config.get_db_path() == old_db
    # 常量是快照，不是真相：证明调用时解析
    assert reader_config.DB_PATH != old_db

    conn = sqlite3.connect(str(reader_config.get_db_path()))
    try:
        assert conn.execute("SELECT COUNT(*) FROM novels").fetchone()[0] == 1
    finally:
        conn.close()

    monkeypatch.delenv("AI_READER_DATA_DIR")
    assert reader_config.get_data_dir() == Path(lzh_paths.DATA_DIR)


def test_h2_reader_default_is_inside_software_dir(monkeypatch):
    monkeypatch.delenv("AI_READER_DATA_DIR", raising=False)
    assert reader_config.get_data_dir() == Path(lzh_paths.DATA_DIR)
    assert reader_config.get_chroma_dir() == Path(lzh_paths.DATA_DIR) / "reader-chroma"
    assert reader_config.get_geonames_dir() == Path(lzh_paths.DATA_DIR) / "reader-geonames"
    assert reader_config.get_data_dir() != Path.home() / ".ai-reader-v2"


# ============================================================
# 附加：库内一次性导入函数也要幂等、只读旧库
# ============================================================

def test_j_import_legacy_function_is_idempotent(tmp_path):
    legacy = tmp_path / "legacy-home"
    src = _make_episodic_db(legacy)
    target = tmp_path / "software-data"
    target.mkdir()

    first = em.import_legacy_episodic_db(target_dir=str(target), legacy_dir=str(legacy))
    assert first["status"] == "imported"
    assert first["counts"] == {"episodes": 3, "sessions": 2, "notes": 4}
    assert src.exists(), "导入不得移动/删除旧库"

    second = em.import_legacy_episodic_db(target_dir=str(target), legacy_dir=str(legacy))
    assert second["status"] == "already-migrated"
    assert second["episodes"] == 3

    assert em.sqlite_table_counts(str(target / "episodic_memory.db")) == first["counts"]


# ============================================================
# 附加：对账/计数绝不能碰用户目录（mode=ro 打开 WAL 库会生成 -shm，实测踩过）
# ============================================================

def test_k_counting_never_adds_files_to_source_dir(tmp_path):
    legacy_episodic, _lr, _dd = _layers(tmp_path)
    src = _make_episodic_db(legacy_episodic)

    conn = sqlite3.connect(str(src))
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("INSERT INTO notes VALUES (99, 'x')")
        conn.commit()
        before = {p.name for p in legacy_episodic.iterdir()}

        counts = em.sqlite_table_counts(str(src))
        after = {p.name for p in legacy_episodic.iterdir()}
    finally:
        conn.close()

    assert after <= before, f"计数不得新增文件：多了 {after - before}"
    assert counts["notes"] == 5, "WAL 里的行也要算进来（快照读精确）"

"""
test_snapshot_archive.py
测试作品全维度热快照归档、校验与自愈恢复（K.1 & K.2 极端容灾体系）
"""

import io
import json
import zipfile
import pytest
import aiosqlite
from pathlib import Path
from unittest.mock import patch

from app.services.novel_snapshot_archive_service import NovelSnapshotArchiveService


@pytest.fixture
async def setup_test_novel_db(tmp_path):
    """创建隔离的 SQLite 测试数据库，填充作品、章节及衍生数据"""
    db_file = tmp_path / "test_snapshot.db"
    async with aiosqlite.connect(str(db_file)) as db:
        await db.execute("""
            CREATE TABLE novels (
                id TEXT PRIMARY KEY,
                title TEXT,
                description TEXT,
                genre TEXT,
                tags TEXT,
                status TEXT,
                word_count INTEGER,
                author TEXT,
                cover_url TEXT,
                settings TEXT,
                created_at TEXT,
                updated_at TEXT
            )
        """)
        await db.execute("""
            CREATE TABLE chapters (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                novel_id TEXT,
                title TEXT,
                content TEXT,
                chapter_number INTEGER,
                word_count INTEGER,
                status TEXT,
                created_at TEXT,
                updated_at TEXT
            )
        """)
        await db.execute("""
            CREATE TABLE outlines (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                novel_id TEXT,
                title TEXT,
                description TEXT,
                order_num INTEGER,
                status TEXT,
                target_words INTEGER,
                chapter_number INTEGER,
                act_number INTEGER
            )
        """)
        await db.execute("""
            CREATE TABLE characters (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                novel_id TEXT,
                name TEXT,
                role TEXT,
                description TEXT,
                personality TEXT,
                appearance TEXT,
                background TEXT,
                avatar_url TEXT
            )
        """)
        await db.execute("""
            CREATE TABLE character_relations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                novel_id TEXT,
                source_character_id INTEGER,
                target_character_id INTEGER,
                relation_type TEXT,
                description TEXT,
                strength REAL
            )
        """)
        await db.execute("""
            CREATE TABLE foreshadowings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                novel_id TEXT,
                title TEXT,
                content TEXT,
                planted_chapter INTEGER,
                resolved_chapter INTEGER,
                status TEXT
            )
        """)
        await db.execute("""
            CREATE TABLE causality_chains (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                novel_id TEXT,
                cause TEXT,
                effect TEXT,
                trigger_condition TEXT,
                chapter_id INTEGER,
                status TEXT
            )
        """)

        # 插入测试数据
        await db.execute(
            """INSERT INTO novels (id, title, description, genre, tags, status, word_count, author, cover_url, settings, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                "nov_snap_101",
                "星海归途",
                "人类最后的深空方舟，在无尽寂静中寻找宜居星。",
                "科幻",
                json.dumps(["太空歌剧", "硬科幻"]),
                "ongoing",
                5000,
                "深空旅人",
                "/api/uploads/cover_nov_snap_101.png",
                json.dumps({"theme": "dark"}),
                "2026-11-20T20:00:00",
                "2026-11-20T22:00:00",
            ),
        )
        await db.execute(
            """INSERT INTO chapters (novel_id, title, content, chapter_number, word_count, status, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            ("nov_snap_101", "第1章 冰封之眠", "冬眠舱指示灯转为幽蓝，主控计算机唤醒了领航员。", 1, 2500, "published", "2026-11-20T20:10:00", "2026-11-20T20:10:00"),
        )
        await db.execute(
            """INSERT INTO chapters (novel_id, title, content, chapter_number, word_count, status, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            ("nov_snap_101", "第2章 观测暗斑", "引力透镜中出现了一圈不自然的暗环。", 2, 2500, "draft", "2026-11-20T21:00:00", "2026-11-20T21:00:00"),
        )
        await db.execute(
            """INSERT INTO outlines (novel_id, title, description, order_num, status, target_words, chapter_number, act_number)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            ("nov_snap_101", "卷一：迷航之启", "苏醒与危机初现", 1, "completed", 50000, 1, 1),
        )
        await db.execute(
            """INSERT INTO characters (novel_id, name, role, description, personality, appearance, background, avatar_url)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            ("nov_snap_101", "李昂", "protagonist", "深空领航员", "冷静沉稳", "黑发黑瞳", "前地月联军军官", ""),
        )
        await db.execute(
            """INSERT INTO foreshadowings (novel_id, title, content, planted_chapter, resolved_chapter, status)
               VALUES (?, ?, ?, ?, ?, ?)""",
            ("nov_snap_101", "异动的引力波", "早在方舟起航前就记录到的反常波动", 1, None, "planted"),
        )
        await db.commit()

    return db_file


@pytest.mark.asyncio
async def test_snapshot_archive_lifecycle(setup_test_novel_db, tmp_path):
    """测试热快照生成、校验、篡改检测与自愈恢复完整生命周期"""
    db_file = setup_test_novel_db

    async def get_test_db():
        return await aiosqlite.connect(str(db_file))

    with patch("app.services.novel_snapshot_archive_service.get_standalone_db", side_effect=get_test_db):
        # 1. 执行快照归档
        archive_res = await NovelSnapshotArchiveService.archive(novel_id="nov_snap_101")
        assert "record_id" in archive_res
        assert "filepath" in archive_res
        assert archive_res["stats"]["total_chapters"] == 2
        assert archive_res["stats"]["total_characters"] == 1
        assert archive_res["stats"]["total_foreshadowings"] == 1

        archive_path = Path(archive_res["filepath"])
        assert archive_path.exists()
        assert archive_path.suffix == ".lzhbook"

        # 2. 校验合格快照
        verify_ok = NovelSnapshotArchiveService.verify_archive(str(archive_path))
        assert verify_ok["is_valid"] is True
        assert len(verify_ok["errors"]) == 0
        assert verify_ok["manifest"]["novel_title"] == "星海归途"
        assert verify_ok["verified_files"] > 0

        # 3. 校验篡改快照（构造篡改包）
        tampered_path = tmp_path / "tampered.lzhbook"
        with zipfile.ZipFile(archive_path, "r") as src_z:
            with zipfile.ZipFile(tampered_path, "w", zipfile.ZIP_DEFLATED) as dst_z:
                for item in src_z.infolist():
                    data = src_z.read(item.filename)
                    if item.filename == "data.json":
                        # 故意修改 data.json 一个字符
                        data = data.replace("人类最后的深空方舟".encode("utf-8"), "被恶意篡改的假数据".encode("utf-8"))
                    dst_z.writestr(item, data)

        verify_fail = NovelSnapshotArchiveService.verify_archive(str(tampered_path))
        assert verify_fail["is_valid"] is False
        assert any("散列值不匹配" in err and "data.json" in err for err in verify_fail["errors"])

        # 4. 从合格快照还原（分配新作品 ID 还原）
        restore_res = await NovelSnapshotArchiveService.restore_archive(str(archive_path), overwrite=False)
        assert restore_res["restored_chapters"] == 2
        assert restore_res["restored_characters"] == 1
        assert restore_res["restored_foreshadowings"] == 1

        # 验证新作品已成功落库
        async with aiosqlite.connect(str(db_file)) as check_db:
            cur = await check_db.execute("SELECT id, title FROM novels WHERE id = ?", (restore_res["novel_id"],))
            row = await cur.fetchone()
            assert row is not None
            assert "已恢复" in row[1]

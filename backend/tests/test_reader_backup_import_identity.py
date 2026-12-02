"""reader_v2 备份导入的身份回归：撞车按 id 判、包里带的 id 必须被沿用。

背景（09-23 实测）：
- `reader.db` 里 22/22 本书的 id 都是 `bridge-<创作侧作品id>`，创作侧 `canonical.py`
  就按这个拼法回查人物别名，且整个查询包在 `except Exception: return {}` 里。
  旧 `import_novel` 无条件 `uuid4()`，恢复一次备份就把这条桥静默打断。
- 旧撞车判定按 **标题**，而本库 22 本只有 9 个不同标题；`WHERE title = ?` +
  `fetchone()`（无 ORDER BY）让"覆盖 A"随机删掉同名多本里的某一整本，
  外键 ON DELETE CASCADE 连带清空它的章节与实体词典。
- 旧 `existing_titles` 在循环前取一次、循环里从不更新，同 id 条目会被重复写入。

全部跑在临时 SQLite 真实 schema 上（只改 sqlite_db.DB_PATH，
get_connection 在调用时读它），所以 id、级联、行数都是真结果。
"""
import io
import json
import sqlite3
import zipfile
from pathlib import Path

import pytest

from app.reader_v2.db import sqlite_db as sd
from app.reader_v2.services import backup_service as bs
from app.reader_v2.services import export_service as es


def _novel(novel_id: str, title: str, *, file_hash: str = "", chapters: int = 2) -> dict:
    return {
        "format_version": 5,
        "novel": {
            "id": novel_id,
            "title": title,
            "author": "作者",
            "file_hash": file_hash or f"hash-{novel_id}",
            "total_chapters": chapters,
            "total_words": 10 * chapters,
            "prescan_status": "pending",
            "synopsis": None,
            "created_at": "2026-01-01T00:00:00",
            "updated_at": "2026-01-01T00:00:00",
        },
        "chapters": [
            {
                "chapter_num": i + 1, "volume_num": 1, "volume_title": "",
                "title": f"第{i + 1}章", "content": "正文" * 10, "word_count": 10,
                "analysis_status": "completed", "analyzed_at": None,
                "is_excluded": 0, "analysis_error": None, "error_type": None,
            }
            for i in range(chapters)
        ],
    }


def _zip(entries: dict[str, dict], *, novel_count: int | None = None) -> bytes:
    """entries: zip 内路径 -> 单本书 JSON。路径可与 novel.id 不同，用于造病态包。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for path, payload in entries.items():
            zf.writestr(path, json.dumps(payload, ensure_ascii=False))
        novels = list(entries.values())
        zf.writestr(
            "manifest.json",
            json.dumps({
                "backup_format_version": bs.BACKUP_FORMAT_VERSION,
                "exported_at": "2026-01-01T00:00:00",
                "app_version": "test",
                "novel_count": novel_count if novel_count is not None else len(novels),
                "source_novel_count": novel_count if novel_count is not None else len(novels),
                "failed": [],
                "novels": [
                    {"id": n["novel"]["id"], "title": n["novel"]["title"],
                     "total_chapters": n["novel"]["total_chapters"]}
                    for n in novels
                ],
            }, ensure_ascii=False),
        )
    return buf.getvalue()


def _pkg(*novels: dict) -> bytes:
    return _zip({f"novels/{n['novel']['id']}.json": n for n in novels})


@pytest.fixture()
async def db_path(tmp_path, monkeypatch):
    path = tmp_path / "reader.db"
    monkeypatch.setattr(sd, "DB_PATH", path)
    await sd.init_db()
    return path


async def _import(pkg: bytes, mode: str = "skip") -> dict:
    """跑 import_all 并钉死一条：不许有被吞掉的失败。

    import_all 把逐本异常收进 errors 列表返回，不检查的话"覆盖根本没发生"和
    "覆盖成功"在返回值上长得一模一样——本轮我新加的 bookmarks DELETE 抛错，
    就是这么把整个覆盖导入静默吞掉的（测试靠章节数才发现）。
    """
    result = await bs.import_all(pkg, mode)  # noqa: B909 —— 这里是包装本体
    assert result["errors"] == [], f"有本被静默跳过，导入没真正发生：{result['errors']}"
    return result


def _q(db: Path, sql: str):
    conn = sqlite3.connect(str(db))
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


async def test_packed_bridge_id_is_reused_not_replaced_by_uuid(db_path):
    """恢复后 id 必须还是 bridge-xxx，否则创作侧按 bridge- 拼的别名查询全部落空。"""
    result = await _import(_pkg(_novel("bridge-42", "人在高武")), "skip")

    assert result["created"] == 1
    ids = [r[0] for r in _q(db_path, "SELECT id FROM novels")]
    assert ids == ["bridge-42"], f"id 被换成 uuid 了：{ids}"


async def test_overwrite_does_not_delete_a_different_book_with_same_title(db_path):
    """两本同名不同 id：覆盖 a1 绝不能碰 a2。"""
    await es.import_novel(_novel("a1", "归墟纪元"))
    await es.import_novel(_novel("a2", "归墟纪元"))
    assert len(_q(db_path, "SELECT id FROM novels")) == 2

    await _import(_pkg(_novel("a1", "归墟纪元", chapters=1)), "overwrite")

    ids = sorted(r[0] for r in _q(db_path, "SELECT id FROM novels"))
    assert ids == ["a1", "a2"], f"同名书被误删：{ids}"
    per = dict(_q(db_path, "SELECT novel_id, COUNT(*) FROM chapters GROUP BY novel_id"))
    assert per == {"a1": 1, "a2": 2}, f"章节被连带改坏：{per}"


async def test_same_id_twice_in_one_package_is_not_written_twice(db_path):
    """一个包里两本同 id（zip 路径不同）：第二次必须认出"刚写过"，不能变两行。"""
    pkg = _zip({
        "novels/x1.json": _novel("dup-1", "同 id 第一条", chapters=1),
        "novels/x2.json": _novel("dup-1", "同 id 第二条", chapters=3),
    })
    result = await _import(pkg, "overwrite")

    rows = _q(db_path, "SELECT id FROM novels")
    assert len(rows) == 1, f"同 id 写成了 {len(rows)} 行（旧逻辑会各奔 uuid 变成两行）"
    # 第一条是新增、第二条认出撞车后走覆盖：两次写入、最终一行，这是对的
    assert (result["created"], result["overwritten"]) == (1, 1)
    assert result["imported"] == 1 + 1
    assert _q(db_path, "SELECT COUNT(*) FROM chapters")[0][0] == 3, "后一条没覆盖前一条"
    assert _q(db_path, "SELECT title FROM novels")[0][0] == "同 id 第二条"


async def test_reimporting_the_same_package_is_idempotent(db_path):
    """skip 模式下重复导入整包：不该多出一行。"""
    pkg = _pkg(_novel("b1", "书一"), _novel("b2", "书二"))
    first = await _import(pkg, "skip")
    second = await _import(pkg, "skip")

    assert (first["created"], first["skipped"]) == (2, 0)
    assert (second["created"], second["skipped"]) == (0, 2)
    assert len(_q(db_path, "SELECT id FROM novels")) == 2


async def test_preview_counts_conflicts_by_id_not_title(db_path):
    """空库不该报冲突；两本同名但 id 不同，导入后应各自被认出。"""
    pkg = _pkg(_novel("t1", "调试"), _novel("t2", "调试"))

    empty = await bs.preview_backup_import(pkg)
    assert empty["conflict_count"] == 0, "空库却报冲突，说明还在按标题判"

    await _import(pkg, "skip")
    again = await bs.preview_backup_import(pkg)
    assert again["conflict_count"] == 2, "已存在的两本没被认出来"


async def test_preview_flags_same_title_different_id_as_ambiguity(db_path):
    """标题撞车但 id 不同：不判冲突（不能擅自删），但必须标出来让用户看见。"""
    await es.import_novel(_novel("existing-x", "调试"))

    preview = await bs.preview_backup_import(_pkg(_novel("new-y", "调试")))
    entry = preview["novels"][0]
    assert entry["conflict"] is False, "id 不同不该判成撞车"
    assert entry["same_title_exists"] is True, "重名必须提示，否则用户只看到'怎么多了一本'"


async def test_v1_package_is_rejected_with_an_actionable_message(db_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("manifest.json", json.dumps({"backup_format_version": 1, "novels": []}))
    with pytest.raises(ValueError) as exc:
        await bs.preview_backup_import(buf.getvalue())
    msg = str(exc.value)
    assert "v2" in msg and "重新导出" in msg, f"报错没说清怎么办：{msg}"


async def test_overwrite_leaves_no_orphan_bookmarks(db_path):
    """bookmarks 是唯一没声明外键的子表，覆盖导入时必须显式清掉，否则留孤儿。

    这张表由 chapter_store 懒建（不在 _SCHEMA_SQL 里），所以 DDL 与它保持一致——
    顺带钉住另一件事：表还不存在时导入也不能炸（新库场景）。
    """
    import sqlite3

    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS bookmarks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT NOT NULL,
            chapter_num INTEGER NOT NULL,
            scroll_position REAL DEFAULT 0,
            note TEXT DEFAULT '',
            created_at TEXT DEFAULT (datetime('now')),
            UNIQUE(novel_id, chapter_num, scroll_position)
        )
        """
    )
    conn.execute(
        "INSERT INTO bookmarks (novel_id, chapter_num, scroll_position, note)"
        " VALUES ('d1', 1, 0.5, '旧书签')"
    )
    conn.commit()
    conn.close()

    await es.import_novel(_novel("d1", "有书签的书", chapters=5))
    result = await _import(_pkg(_novel("d1", "有书签的书", chapters=1)), "overwrite")

    orphans = _q(db_path, "SELECT id FROM bookmarks WHERE novel_id NOT IN (SELECT id FROM novels)")
    assert not orphans, f"覆盖后留下孤儿书签：{orphans}"


async def test_cascade_still_cleans_children_after_overwrite(db_path):
    """改身份逻辑不能把级联清理改坏：覆盖后旧章节不能残留。"""
    await es.import_novel(_novel("c1", "长书", chapters=5))
    await _import(_pkg(_novel("c1", "长书", chapters=1)), "overwrite")

    assert _q(db_path, "SELECT COUNT(*) FROM chapters")[0][0] == 1
    assert _q(db_path, "SELECT COUNT(*) FROM chapters WHERE novel_id = 'c1'")[0][0] == 1

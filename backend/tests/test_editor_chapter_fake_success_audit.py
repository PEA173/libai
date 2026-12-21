"""编辑器严查回归：不存在的书/章不许假成功。

实测旧实现：往不存在的 novel_id 建章报 success 成孤儿章；PUT 不存在
章节报 success 还写幽灵版本；PUT summary 不存在章节报 success。
修复后三者与 publish/versions 同口径 404。
"""
import asyncio

import pytest
from fastapi import HTTPException


@pytest.fixture(scope="module", autouse=True)
def _tables():
    import sqlite3
    from app.core.paths import DATABASE_PATH
    con = sqlite3.connect(str(DATABASE_PATH))
    try:
        con.execute("CREATE TABLE IF NOT EXISTS novels (id TEXT PRIMARY KEY, title TEXT)")
        con.execute("""CREATE TABLE IF NOT EXISTS chapters (
            id TEXT PRIMARY KEY, novel_id TEXT, title TEXT, content TEXT,
            chapter_number INTEGER, word_count INTEGER, status TEXT,
            content_hash TEXT, summary TEXT, created_at TEXT, updated_at TEXT)""")
        con.execute("""CREATE TABLE IF NOT EXISTS pf_chapter_versions (
            id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT, chapter_no INTEGER,
            version_no INTEGER, content TEXT, created_at TEXT, chapter_id TEXT,
            source TEXT, revision_id TEXT, word_count INTEGER,
            published INTEGER DEFAULT 0, published_at TEXT)""")
        con.commit()
    finally:
        con.close()


def _run(coro):
    return asyncio.run(coro)


def test_create_chapter_nonexistent_novel_404():
    from app.api.novel import CreateChapterRequest, create_chapter

    with pytest.raises(HTTPException) as ei:
        _run(create_chapter("audit-nonexistent-novel", CreateChapterRequest(title="x", content="正文")))
    assert ei.value.status_code == 404


def test_update_chapter_nonexistent_404():
    from app.api.novel import UpdateChapterRequest, update_chapter
    from fastapi import BackgroundTasks

    with pytest.raises(HTTPException) as ei:
        _run(update_chapter("audit-nonexistent-novel", "audit-nonexistent-ch",
                            UpdateChapterRequest(content="正文"), BackgroundTasks()))
    assert ei.value.status_code == 404


def test_update_chapter_summary_nonexistent_404():
    from app.api.novel import update_chapter_summary

    with pytest.raises(HTTPException) as ei:
        _run(update_chapter_summary("audit-nonexistent-novel", "audit-nonexistent-ch", "摘要"))
    assert ei.value.status_code == 404


def test_publish_chapter_without_any_version():
    """建章/导入落正文、从未编辑过的章没有版本行，定稿不能 404。"""
    import sqlite3
    from app.core.paths import DATABASE_PATH
    con = sqlite3.connect(str(DATABASE_PATH))
    try:
        con.execute("INSERT OR REPLACE INTO novels (id,title) VALUES ('audit-pub-novel','定稿书')")
        con.execute(
            "INSERT OR REPLACE INTO chapters (id,novel_id,title,content,chapter_number,word_count) "
            "VALUES ('audit-pub-ch','audit-pub-novel','第一章','从未编辑过的正文',1,8)")
        con.execute(
            "INSERT OR REPLACE INTO chapters (id,novel_id,title,content,chapter_number,word_count) "
            "VALUES ('audit-empty-ch','audit-pub-novel','第二章','',2,0)")
        con.commit()
    finally:
        con.close()
    from app.api.novel import publish_chapter_version
    r = _run(publish_chapter_version("audit-pub-novel", "audit-pub-ch", None))
    assert r["data"]["published_version"] >= 1
    with pytest.raises(HTTPException) as ei:
        _run(publish_chapter_version("audit-pub-novel", "audit-empty-ch", None))
    assert ei.value.status_code == 422


def test_update_chapter_conflict_409():
    """双窗口：带旧 base_updated_at 保存不同正文 ⇒ 409，不静默覆盖。"""
    import sqlite3
    from app.core.paths import DATABASE_PATH
    con = sqlite3.connect(str(DATABASE_PATH))
    try:
        con.execute("INSERT OR REPLACE INTO novels (id,title) VALUES ('audit-conf-novel','冲突书')")
        con.execute(
            "INSERT OR REPLACE INTO chapters (id,novel_id,title,content,chapter_number,word_count,updated_at) "
            "VALUES ('audit-conf-ch','audit-conf-novel','第一章','外部窗口的正文',1,7,'2026-12-21T12:00:00')")
        con.commit()
    finally:
        con.close()
    from app.api.novel import UpdateChapterRequest, update_chapter
    from fastapi import BackgroundTasks
    with pytest.raises(HTTPException) as ei:
        _run(update_chapter("audit-conf-novel", "audit-conf-ch",
                            UpdateChapterRequest(content="本窗口正文", base_updated_at="2026-12-21T11:00:00"),
                            BackgroundTasks()))
    assert ei.value.status_code == 409
    # 基准一致则正常保存并回服务端 updated_at
    r = _run(update_chapter("audit-conf-novel", "audit-conf-ch",
                            UpdateChapterRequest(content="本窗口正文", base_updated_at="2026-12-21T12:00:00"),
                            BackgroundTasks()))
    assert r["data"]["updated_at"]

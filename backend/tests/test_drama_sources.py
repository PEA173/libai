"""漫剧三源立项的「正文从哪来」测试（0 token，临时库，不碰 app.db）

钉的是 2026-10-04 抓到的那条死链路：B 源（AI 扫榜）与 C 源（导入文本）立项后
`novel_id` 都是空，于是「解析原著」必然失败——榜上前 12 本里 0 本在本地有正文。
现在的口径：C 源立项即把正文切成 novels/chapters；B 源立项先探测，探不到就把项目
标成 needs_text（不硬拦，但状态摆明），抓完正文用 link-text 绑定。
"""

from __future__ import annotations

import sqlite3
import uuid

import pytest

from app.core.database import _init_drama_tables
from app.services.drama import projects as svc

NOVELS_DDL = """
CREATE TABLE novels (
    id TEXT PRIMARY KEY, title TEXT NOT NULL, author TEXT DEFAULT '',
    description TEXT DEFAULT '', genre TEXT DEFAULT '', status TEXT DEFAULT '',
    word_count INTEGER DEFAULT 0, created_at INTEGER DEFAULT 0, updated_at INTEGER DEFAULT 0,
    source_book_id TEXT DEFAULT ''
);
"""
CHAPTERS_DDL = """
CREATE TABLE chapters (
    id TEXT PRIMARY KEY, novel_id TEXT NOT NULL, title TEXT DEFAULT '', content TEXT DEFAULT '',
    chapter_number INTEGER DEFAULT 0, word_count INTEGER DEFAULT 0, status TEXT DEFAULT 'draft',
    created_at INTEGER DEFAULT 0, updated_at INTEGER DEFAULT 0, summary TEXT DEFAULT '',
    content_hash TEXT DEFAULT ''
);
"""
RANKING_DDL = """
CREATE TABLE ranking_books (
    id INTEGER PRIMARY KEY AUTOINCREMENT, book_id TEXT, name TEXT, author TEXT,
    words INTEGER, status TEXT, platform TEXT, category TEXT, heat INTEGER, updated_at INTEGER
);
"""
# 下载书库（novel_assistant.db）的真实列形：novels 带 source_book_id/downloaded_chapters/
# total_chapters/status，chapters **没有** summary/content_hash —— 与 app.db 不通用。
# 测试必须自带一份书库，否则会在读用户真实的 357MB 数据。
LIB_NOVELS_DDL = """
CREATE TABLE novels (
    id TEXT PRIMARY KEY, title TEXT, author TEXT, description TEXT, cover_url TEXT,
    genre TEXT, status TEXT, downloaded_chapters INTEGER, total_chapters INTEGER,
    source_platform TEXT, source_book_id TEXT, created_at TEXT, updated_at TEXT,
    error_message TEXT
);
"""
LIB_CHAPTERS_DDL = """
CREATE TABLE chapters (
    id TEXT PRIMARY KEY, novel_id TEXT, title TEXT, content TEXT,
    chapter_number INTEGER, word_count INTEGER, created_at TEXT
);
"""

THREE_CHAPTERS = (
    "第1章 觉醒\n" + "林九站在讲台上，同学注视着。" * 12 + "\n\n"
    "第2章 引渡\n" + "白光落下，2066年的画面浮现。" * 12 + "\n\n"
    "第3章 代价\n" + "他握紧拳头，脸色发白。" * 12
)


@pytest.fixture()
def tmp_dbs(tmp_path, monkeypatch):
    """三个库全部指到临时文件：创作侧 app.db、爬虫 crawler.db、下载书库 novel_assistant.db。

    不 patch 书库的话，`find_local_novel` 会去读用户真实的 357MB novel_assistant.db ——
    测试就会随本机书库里有没有同名书而飘移。
    """
    import asyncio

    import aiosqlite

    app_db = tmp_path / "app.db"
    crawler_db = tmp_path / "crawler.db"
    library_db = tmp_path / "novel_assistant.db"

    con = sqlite3.connect(str(app_db))
    con.executescript(NOVELS_DDL + CHAPTERS_DDL)
    con.commit()
    con.close()

    async def _mk():
        async with aiosqlite.connect(str(app_db)) as db:
            await _init_drama_tables(db)
            await db.commit()
    asyncio.run(_mk())

    lcon = sqlite3.connect(str(library_db))
    lcon.executescript(LIB_NOVELS_DDL + LIB_CHAPTERS_DDL)
    lcon.commit()
    lcon.close()

    ccon = sqlite3.connect(str(crawler_db))
    ccon.executescript(RANKING_DDL)
    for bid, name in (("fanqie_7000000000000000001", "榜上无正文的书"),
                      ("fanqie_7000000000000000002", "书库已完整的书"),
                      ("fanqie_7000000000000000003", "书库只下一半的书")):
        ccon.execute(
            "INSERT INTO ranking_books (book_id,name,author,words,status,platform,category,heat,updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (bid, name, "甲", 90000, "连载中", "fanqie", "都市高武", 1234, 1))
    ccon.commit()
    ccon.close()

    monkeypatch.setattr(svc, "DATABASE_PATH", str(app_db))
    monkeypatch.setattr(svc, "CRAWLER_DB_PATH", str(crawler_db))
    monkeypatch.setattr(svc, "_library_db_path", lambda: str(library_db))
    return {"app": str(app_db), "crawler": str(crawler_db), "library": str(library_db)}


def _seed_library(db: str, *, novel_id: str, title: str, source_book_id: str,
                  status: str, have: int, total: int) -> None:
    """往下载书库塞一本书 + have 章正文。"""
    con = sqlite3.connect(db)
    con.execute("INSERT INTO novels (id,title,author,status,downloaded_chapters,total_chapters,"
                "source_platform,source_book_id,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (novel_id, title, "甲", status, have, total, "fanqie", source_book_id, "1", "1"))
    for i in range(1, have + 1):
        con.execute("INSERT INTO chapters (id,novel_id,title,content,chapter_number,word_count,"
                    "created_at) VALUES (?,?,?,?,?,?,?)",
                    (f"{novel_id}_c{i}", novel_id, f"第{i}章", f"正文{i}" * 30, i, 150, "1"))
    con.commit()
    con.close()


def _rows(db: str, sql: str, params: tuple = ()):
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in con.execute(sql, params).fetchall()]
    finally:
        con.close()


async def test_导入源立项必须把正文切成章节(tmp_dbs):
    source = svc.resolve_import_source("我的书.txt", THREE_CHAPTERS)
    project_id = await svc.create_project(source=source)

    project = _rows(tmp_dbs["app"], "SELECT * FROM drama_projects WHERE id=?", (project_id,))[0]
    assert project["novel_id"], "导入源立项后必须绑上 novel_id，否则解析读不到正文"
    assert project["status"] == "draft", f"有正文的项目不该被标成 {project['status']}"

    chapters = _rows(tmp_dbs["app"], "SELECT * FROM chapters WHERE novel_id=? ORDER BY chapter_number",
                     (project["novel_id"],))
    assert len(chapters) == 3, f"切出 {len(chapters)} 章，应为 3 章"
    assert all(c["content"].strip() for c in chapters), "有章节正文为空"
    assert sum(c["word_count"] for c in chapters) > 100

    detail = await svc.get_project(project_id)
    assert detail["text_status"]["has_text"] is True
    assert detail["text_status"]["chapter_count"] == 3


async def test_榜上无正文的书立项标needs_text且不硬拦(tmp_dbs):
    source = await svc.resolve_ranking_source("fanqie_7000000000000000001")
    assert source["has_text"] is False and source["novel_id"] == ""
    project_id = await svc.create_project(source=source)

    project = _rows(tmp_dbs["app"], "SELECT * FROM drama_projects WHERE id=?", (project_id,))[0]
    assert project["status"] == "needs_text", "没正文必须把状态摆明，不能装成可生产"
    detail = await svc.get_project(project_id)
    assert detail["text_status"]["has_text"] is False
    assert detail["text_status"]["bindable_novel_id"] is None


async def test_正文入库后link才绑得上(tmp_dbs):
    source = await svc.resolve_ranking_source("fanqie_7000000000000000001")
    project_id = await svc.create_project(source=source)

    # 还没抓正文：绑定必须失败并说明原因，不许"看起来成功了但其实没绑"
    with pytest.raises(ValueError, match="仍然没有"):
        await svc.link_project_text(project_id)

    novel_id = uuid.uuid4().hex
    con = sqlite3.connect(tmp_dbs["app"])
    con.execute("INSERT INTO novels (id,title,author,source_book_id,word_count,created_at,updated_at)"
                " VALUES (?,?,?,?,?,?,?)",
                (novel_id, "榜上无正文的书", "甲", "7000000000000000001", 91234, 1, 1))
    con.execute("INSERT INTO chapters (id,novel_id,title,content,chapter_number,word_count,status,"
                "created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (uuid.uuid4().hex, novel_id, "第1章 开场", "正文内容" * 40, 1, 160, "draft", 1, 1))
    con.commit()
    con.close()

    out = await svc.link_project_text(project_id)
    assert out["linked"] is True and out["novel_id"] == novel_id
    project = _rows(tmp_dbs["app"], "SELECT * FROM drama_projects WHERE id=?", (project_id,))[0]
    assert project["novel_id"] == novel_id and project["status"] == "draft"

    again = await svc.link_project_text(project_id)
    assert again["already"] is True, "重复绑定必须幂等返回，不能再探一次改数据"


async def test_同名多本时按章节数最多的绑(tmp_dbs):
    con = sqlite3.connect(tmp_dbs["app"])
    for i, n_ch in enumerate((1, 5)):
        nid = f"novel_{i}"
        con.execute("INSERT INTO novels (id,title,word_count,created_at,updated_at) VALUES (?,?,?,?,?)",
                    (nid, "重复书名", 1000, 1, 1))
        for c in range(n_ch):
            con.execute("INSERT INTO chapters (id,novel_id,title,content,chapter_number,word_count,"
                        "status,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                        (f"{nid}_{c}", nid, f"第{c + 1}章", "字" * 50, c + 1, 50, "draft", 1, 1))
    con.commit()
    con.close()

    got = await svc.find_local_novel(title="重复书名")
    assert got["id"] == "novel_1" and got["chapter_count"] == 5, "该拿正文最全的那本"


async def test_负控制_查无此书与空文本都必须抛错(tmp_dbs):
    assert await svc.find_local_novel(book_id="fanqie_000", title="根本没这本书") is None
    with pytest.raises(ValueError, match="过短"):
        svc.resolve_import_source("空.txt", "几个字")
    with pytest.raises(ValueError, match="榜上作品不存在"):
        await svc.resolve_ranking_source("fanqie_9999999999")
    with pytest.raises(ValueError, match="漫剧项目不存在"):
        await svc.link_project_text("not-a-project")


async def test_书库已完整的书直接绑定不发起抓取(tmp_dbs):
    _seed_library(tmp_dbs["library"], novel_id="lib_1", title="书库已完整的书",
                  source_book_id="7000000000000000002", status="completed", have=40, total=40)
    source = await svc.resolve_ranking_source("fanqie_7000000000000000002")
    assert source["has_text"] is True and source["text_complete"] is True
    assert source["text_store"] == "library" and source["missing_chapters"] == 0

    project_id = await svc.create_project(source=source)
    p = _rows(tmp_dbs["app"], "SELECT * FROM drama_projects WHERE id=?", (project_id,))[0]
    assert p["novel_id"] == "lib_1" and p["text_store"] == "library"
    assert p["status"] == "draft", "书库里已有完整正文，不该被标成 needs_text"
    detail = await svc.get_project(project_id)
    assert detail["text_status"]["store"] == "library"
    assert detail["text_status"]["chapter_count"] == 40


async def test_书库只下一半时算缺章而不是没正文(tmp_dbs):
    _seed_library(tmp_dbs["library"], novel_id="lib_2", title="书库只下一半的书",
                  source_book_id="7000000000000000003", status="partial", have=7, total=1200)
    source = await svc.resolve_ranking_source("fanqie_7000000000000000003")
    assert source["has_text"] is True, "有 7 章就是有部分正文，说成没正文会误导去重抓整本"
    assert source["text_complete"] is False
    assert source["missing_chapters"] == 1193, "缺多少章必须报实数，界面要拿它决定补缺章"


async def test_AI扫榜源一律直接放行不要求确权(tmp_dbs):
    source = await svc.resolve_ranking_source("fanqie_7000000000000000001")
    pid = await svc.create_project(source=source, rights_status="unknown")
    p = _rows(tmp_dbs["app"], "SELECT * FROM drama_projects WHERE id=?", (pid,))[0]
    assert p["rights_status"] == "open_ip", "榜上作品走平台 IP 库，不该再向用户要授权证据"

    # 更高级别的显式选择必须保留，不能被"放行"逻辑降级
    keep = await svc.create_project(source=dict(source), rights_status="licensed")
    assert _rows(tmp_dbs["app"], "SELECT rights_status FROM drama_projects WHERE id=?",
                 (keep,))[0]["rights_status"] == "licensed"

    # A 源不受这条影响：站内作品仍按用户填的走
    novel_src = await svc.resolve_novel_source(_mk_app_novel(tmp_dbs["app"]))
    npid = await svc.create_project(source=novel_src, rights_status="unknown")
    assert _rows(tmp_dbs["app"], "SELECT rights_status FROM drama_projects WHERE id=?",
                 (npid,))[0]["rights_status"] == "unknown"


def _mk_app_novel(db: str) -> str:
    import uuid as _u
    nid = _u.uuid4().hex
    con = sqlite3.connect(db)
    con.execute("INSERT INTO novels (id,title,created_at,updated_at) VALUES (?,?,?,?)",
                (nid, "站内自有作品", 1, 1))
    con.execute("INSERT INTO chapters (id,novel_id,title,content,chapter_number,word_count,"
                "status,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                ("c1", nid, "第1章", "正文" * 50, 1, 100, "draft", 1, 1))
    con.commit()
    con.close()
    return nid


async def test_已绑定到缺章的书本必须报出缺几章(tmp_dbs):
    """不读 total_chapters 的话，"7 章/共 1200 章"会显示成"正文已在库"，把用户骗去点解析。"""
    _seed_library(tmp_dbs["library"], novel_id="lib_3", title="书库只下一半的书",
                  source_book_id="7000000000000000003", status="partial", have=7, total=1200)
    source = await svc.resolve_ranking_source("fanqie_7000000000000000003")
    pid = await svc.create_project(source=source)
    detail = await svc.get_project(pid)
    ts = detail["text_status"]
    assert ts["store"] == "library" and ts["has_text"] is True
    assert ts["chapter_count"] == 7 and ts["total_chapters"] == 1200
    assert ts["missing_chapters"] == 1193, "缺章数必须随绑定一起报出来，不能只在未绑定时算"


async def test_完整度按章数判不信status(tmp_dbs):
    """实测《末日生存方案供应商》status='completed' 但本地 1234 章 / 官方 1272 章，仍缺 38 章。"""
    _seed_library(tmp_dbs["library"], novel_id="lib_4", title="书库只下一半的书",
                  source_book_id="7000000000000000003", status="completed", have=7, total=40)
    source = await svc.resolve_ranking_source("fanqie_7000000000000000003")
    assert source["text_complete"] is False, "status 说 completed 不算，章数不够就是缺"
    assert source["missing_chapters"] == 33
    _seed_library(tmp_dbs["library"], novel_id="lib_5", title="榜上无正文的书",
                  source_book_id="7000000000000000001", status="partial", have=50, total=50)
    ok = await svc.resolve_ranking_source("fanqie_7000000000000000001")
    assert ok["text_complete"] is True and ok["missing_chapters"] == 0, "章数齐了就该判完整"

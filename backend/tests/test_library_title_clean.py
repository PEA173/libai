# -*- coding: utf-8 -*-
"""熔炼选书书名错字残留三处回归（2026-12-20）。

根因：番茄 PUA 旧表 U+E4C5 误映射「夫」（真值「去」，「夫」是 U+E4B1），
榜单路已清洗，残留：
1. 书库旁路 novel_database list/get 输出与 add_novel 入库未清洗，
   /library/novels、/download/list 原样透传存量错字；
2. font_sync_reconciler 广播 clean_candidates 进爬虫内存前未叠锁定表，
   候选误判可冲掉 _load_pua_mapping 已叠好的锁定真值。
（前端草稿固化见 FusionBookPicker.draftReconcile.test.tsx。）
"""
import sqlite3

import pytest

import app.services.font_sync_reconciler as fsr
from app.services.novel_database import NovelDatabase

WRONG_TITLE = "全球死考：刚下刑场你让我夫考试"
RIGHT_TITLE = "全球死考：刚下刑场你让我去考试"


@pytest.fixture
async def novel_db(tmp_path, monkeypatch):
    # 单例 __init__ 会把 db_path 拉回环境路径，必须先指到 tmp 再建实例，
    # 否则导入 downloader API 时的再实例化会把路径换掉。
    monkeypatch.setenv(
        "NOVEL_ASSISTANT_DB_PATH", str(tmp_path / "novel_assistant.db"))
    NovelDatabase.reset_instance()
    db = NovelDatabase()
    NovelDatabase._schema_ready = False
    await db.initialize()
    yield db
    NovelDatabase.reset_instance()


async def test_add_novel_cleans_on_insert(novel_db):
    await novel_db.add_novel({
        "id": "n1",
        "title": WRONG_TITLE,
        "author": "大夫",
        "description": "夫妇练功夫，他让我夫考试",
        "source_book_id": "book-1",
    })
    # 入库即清洗：直读原始行也必须是真值，不是只在输出层遮掩
    conn = sqlite3.connect(novel_db.db_path)
    title, author, desc = conn.execute(
        "SELECT title, author, description FROM novels WHERE id='n1'"
    ).fetchone()
    conn.close()
    assert title == RIGHT_TITLE
    assert author == "大夫"  # 正常词不误伤
    assert desc == "夫妇练功夫，他让我去考试"

    # PUA 原码入库同样按锁定真值解（U+E4C5=去、U+E4B1=夫）
    await novel_db.add_novel({
        "id": "n2", "title": "让我\ue4c5考试", "author": "\ue4b1妇",
        "description": "",
    })
    got = await novel_db.get_novel("n2")
    assert got["title"] == "让我去考试"
    assert got["author"] == "夫妇"


async def test_legacy_rows_cleaned_on_output(novel_db):
    # 存量错字行：绕过 add_novel 直写，模拟旧错表时代入库的数据
    conn = sqlite3.connect(novel_db.db_path)
    conn.execute(
        "INSERT INTO novels (id, title, author, description, source_book_id)"
        " VALUES ('legacy', ?, '大夫', '功夫夫妇', 'book-legacy')",
        (WRONG_TITLE,),
    )
    conn.execute(
        "INSERT INTO novels (id, title, author, description)"
        " VALUES ('normal', '功夫夫妇', '大夫', '农夫与渔夫')",
    )
    conn.commit()
    conn.close()

    listed = {n["id"]: n for n in await novel_db.list_novels()}
    assert listed["legacy"]["title"] == RIGHT_TITLE
    assert listed["legacy"]["author"] == "大夫"
    assert listed["legacy"]["description"] == "功夫夫妇"
    assert listed["normal"]["title"] == "功夫夫妇"

    assert (await novel_db.get_novel("legacy"))["title"] == RIGHT_TITLE
    by_source = await novel_db.get_novel_by_source_book_id("book-legacy")
    assert by_source["title"] == RIGHT_TITLE


async def test_library_endpoints_output_cleaned(novel_db, monkeypatch):
    import app.api.v1.downloader as downloader_api

    conn = sqlite3.connect(novel_db.db_path)
    conn.execute(
        "INSERT INTO novels (id, title, author, description)"
        " VALUES ('legacy', ?, '大夫', '让我夫考试')",
        (WRONG_TITLE,),
    )
    conn.commit()
    conn.close()
    monkeypatch.setattr(downloader_api, "get_novel_database", lambda: novel_db)

    library = await downloader_api.list_library_novels(status=None)
    assert library["novels"][0]["title"] == RIGHT_TITLE
    assert library["novels"][0]["description"] == "让我去考试"

    downloads = await downloader_api.list_downloads()
    assert downloads["novels"][0]["title"] == RIGHT_TITLE
    assert downloads["novels"][0]["author"] == "大夫"


def test_overlay_locked_mapping_wins():
    merged = fsr._overlay_locked_mapping({
        "\ue4c5": "夫",  # 候选误判，真值去
        "\ue4b1": "去",  # 反向误判，真值夫
        "\ue442": "十",  # 真值士
        "\ue41f": "士",  # 真值十
        "\ue600": "某",  # 非锁定键原样保留
    })
    assert merged["\ue4c5"] == "去"
    assert merged["\ue4b1"] == "夫"
    assert merged["\ue442"] == "士"
    assert merged["\ue41f"] == "十"
    assert merged["\ue600"] == "某"


async def test_broadcast_to_crawler_memory_locked_wins(monkeypatch):
    import app.services.crawler_simple as crawler_simple_mod
    import app.services.font_detector as font_detector_mod

    class FakeCrawler:
        def __init__(self):
            self._pua_mapping = {}

        def _load_pua_mapping(self):
            return {"\ue4c5": "去", "\ue4b1": "夫"}

    crawler = FakeCrawler()
    persisted = []
    monkeypatch.setattr(fsr, "purge_font_caches", lambda: 0)
    monkeypatch.setattr(fsr, "reconcile_stored_ranking_books", lambda: 0)
    monkeypatch.setattr(
        fsr, "_persist_dynamic_mapping", lambda c: persisted.append(dict(c)))

    async def fake_reconcile_downloaded():
        return (0, 0)

    monkeypatch.setattr(fsr, "reconcile_downloaded_novels", fake_reconcile_downloaded)

    async def fake_check_font_change():
        return {"changed": False, "font_urls": []}

    async def fake_rebuild(*args, **kwargs):
        # 明文对账候选带旧错表误判：U+E4C5=夫
        return {"mapping": {"\ue4c5": "夫", "\ue4b1": "去"}}

    monkeypatch.setattr(
        font_detector_mod.font_detector, "check_font_change", fake_check_font_change)
    monkeypatch.setattr(
        font_detector_mod.mapping_rebuilder, "rebuild_via_comparison", fake_rebuild)
    monkeypatch.setattr(
        crawler_simple_mod.crawler_manager, "crawlers", {"fanqie": crawler})

    mapping = await fsr.reconcile_fresh_font_mapping(force_purge=True)

    # 爬虫内存（含十进制/十六进制别名键）必须是锁定真值
    assert crawler._pua_mapping["\ue4c5"] == "去"
    assert crawler._pua_mapping[str(0xE4C5)] == "去"
    assert crawler._pua_mapping[hex(0xE4C5)] == "去"
    assert crawler._pua_mapping["\ue4b1"] == "夫"
    # 持久化候选与返回值同样不带误判
    assert persisted and persisted[0]["\ue4c5"] == "去"
    assert mapping["\ue4c5"] == "去"
    assert mapping["\ue4b1"] == "夫"

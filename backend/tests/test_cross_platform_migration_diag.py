# -*- coding: utf-8 -*-
"""2026-12-19 跨平台机会假空态回归。

截图真值：已聚合 7 平台·3,004 本·9 天快照，选起点→番茄却空态
「请先同步至少 2 个平台」。根因：旧阈值「早期萌芽 t_cnt<=3」对
上千本样本的番茄恒不成立 + 后端零结果不给空因、前端文案写死。
"""
import json
import sqlite3

import pytest

import app.services.entity_resolution_service as ers


def _make_db(tmp_path, platform_books):
    """platform_books: {platform: [(name, category, tags), ...]}"""
    db_path = tmp_path / "crawler.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE ranking_books (book_id TEXT, rank INTEGER, name TEXT,"
        " author TEXT, category TEXT, words INTEGER, platform TEXT,"
        " heat INTEGER, tags TEXT, description TEXT, cover_url TEXT,"
        " rank_type TEXT, gender TEXT, updated_at TEXT)")
    bid = 0
    for platform, books in platform_books.items():
        for i, (name, category, tags) in enumerate(books):
            bid += 1
            conn.execute(
                "INSERT INTO ranking_books VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (f"{platform}_{bid}", i + 1, name, f"作者{bid}", category,
                 100000, platform, 1000, json.dumps(tags, ensure_ascii=False),
                 f"{name}的简介", "", "阅读榜", "male", "2026-12-19"))
    conn.commit()
    conn.close()
    return db_path


def _books(prefix, count, category="都市脑洞", tags=("系统",)):
    return [(f"{prefix}第{i}本", category, list(tags)) for i in range(count)]


@pytest.fixture
def seven_platform_db(tmp_path, monkeypatch):
    """构造 7 平台：番茄大样本、起点有番茄低密度热梗「词条合成」。"""
    fanqie = _books("番茄书", 600)
    # 番茄只有 2 本带「词条」标签（0.3%），旧阈值 t_cnt<=3 本可过，
    # 但简介/分类扫描会让更多书命中——这里用标签精确控制命中数。
    fanqie[0] = ("番茄词条书甲", "都市脑洞", ["词条"])
    fanqie[1] = ("番茄词条书乙", "都市脑洞", ["词条"])
    qidian = _books("起点书", 200, category="东方玄幻", tags=("修仙",))
    for i in range(6):  # 起点 6 本「词条合成」= 3%
        qidian[i] = (f"起点词条合成第{i}本", "东方玄幻", ["词条合成", "合成"])
    data = {
        "fanqie": fanqie,
        "qidian": qidian,
        "qimao": _books("七猫书", 150),
        "faloo": _books("飞卢书", 120),
        "jjwxc": _books("晋江书", 100, category="古代言情", tags=("宫斗",)),
        "zhihu_yanyan": _books("盐言书", 80, category="短篇", tags=("反转",)),
        "hongguo": _books("红果剧", 60, category="短剧", tags=("逆袭",)),
    }
    db_path = _make_db(tmp_path, data)
    monkeypatch.setattr(ers, "CRAWLER_DB_PATH", db_path)
    ers._META_CACHE = None
    return db_path


def test_qidian_to_fanqie_has_opportunities(seven_platform_db):
    items, diag = ers.get_cross_platform_migration_with_diagnostics(
        source_platform="qidian", target_platform="fanqie")
    assert diag["reason"] == "ok"
    assert diag["sourceBookCount"] == 200
    assert diag["targetBookCount"] == 600
    assert diag["activePlatformCount"] == 7
    tropes = {op["trope"] for op in items}
    assert "词条合成" in tropes or "合成" in tropes


def test_below_threshold_gives_true_reason(tmp_path, monkeypatch):
    # 两边密度完全一致：真没机会，但空因必须是 below_threshold 而非提示同步
    data = {
        "fanqie": _books("番茄书", 200),
        "qidian": _books("起点书", 200),
        "qimao": _books("七猫书", 100),
    }
    db_path = _make_db(tmp_path, data)
    monkeypatch.setattr(ers, "CRAWLER_DB_PATH", db_path)
    ers._META_CACHE = None
    items, diag = ers.get_cross_platform_migration_with_diagnostics(
        source_platform="qidian", target_platform="fanqie")
    assert items == []
    assert diag["reason"] == "below_threshold"
    assert diag["sourceBookCount"] == 200
    assert diag["targetBookCount"] == 200
    assert diag["evaluatedTermCount"] > 0
    assert diag["nearestCandidates"], "须给出最接近门槛的候选"


def test_no_books_reason(tmp_path, monkeypatch):
    db_path = _make_db(tmp_path, {})
    monkeypatch.setattr(ers, "CRAWLER_DB_PATH", db_path)
    ers._META_CACHE = None
    items, diag = ers.get_cross_platform_migration_with_diagnostics(
        source_platform="qidian", target_platform="fanqie")
    assert items == []
    assert diag["reason"] == "no_books"


def test_source_not_active_reason(tmp_path, monkeypatch):
    data = {"fanqie": _books("番茄书", 100), "qidian": _books("起点书", 3),
            "qimao": _books("七猫书", 100)}
    db_path = _make_db(tmp_path, data)
    monkeypatch.setattr(ers, "CRAWLER_DB_PATH", db_path)
    ers._META_CACHE = None
    items, diag = ers.get_cross_platform_migration_with_diagnostics(
        source_platform="qidian", target_platform="fanqie")
    assert items == []
    assert diag["reason"] == "source_not_active"
    assert diag["sourceBookCount"] == 3


def test_entities_and_macro_diagnostics(seven_platform_db):
    diag = ers.get_entities_diagnostics("不存在的关键词xyz", "all", 0)
    assert diag["reason"] == "search_no_match"
    assert diag["totalBooks"] > 0
    macro = ers.get_macro_diagnostics(0)
    assert macro["reason"] == "no_genre_data"
    assert macro["totalBooks"] > 0

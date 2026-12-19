# -*- coding: utf-8 -*-
"""2026-12-19 榜单字符映射事故回归：去/夫、者/老、士/十、0/o。

根因：backend/pua_mapping_dynamic.json 旧副本 U+E4C5=夫（与 U+E4B1=夫
撞码），且榜单输出层/字形引擎/下载器不叠加锁定表，错解入库成正常汉字
「夫」后原样透传。修复收敛到 app.services.pua_mapping 唯一真源。
"""
import sqlite3

import pytest

from app.services.font_sync_reconciler import reconcile_text_encoding_artifacts
from app.services.pua_mapping import clean_ranking_text, load_pua_mapping

# 截图四本书（2026-12-19 10:48，番茄男频阅读榜悬疑脑洞）真值
SCREENSHOT_BOOKS = [
    ("骇夜：我在恐怖游戏里暴富", "阿一不是阿二",
     "评分刚出后面会涨，无限流+微惊悚+原创副本+无女主。一栋屹立在永夜中的大楼，一群被困于"),
    ("恐怖游戏：开局皮嫁骨吓哭全球！", "芝十黑桃",
     "古法手搓无ai+无女主+微恐。恐怖游戏降临！林夜穿越至此，被选中参与全球恐怖游戏设计。"),
    ("神通者", "天蚕土豆",
     "世间生灵，体生异骨，可铭刻承载诸多灵妙之法，执掌伟力，化火引风，叱雷吒电，吞日摘星，镇魔囚"),
    ("全球死考：刚下刑场你让我去考试", "我爱吃猫片哇",
     "智战+微恐+无限流。死亡高考降临，三千万考生被拉进地狱。当考题被替换成各种恐怖片和灾难"),
]


def test_mapping_locked_hanzi_win():
    m = load_pua_mapping()
    assert m["\ue4c5"] == "去"
    assert m["\ue4b1"] == "夫"
    assert m["\ue442"] == "士"
    assert m["\ue41f"] == "十"
    assert m["\ue4c4"] == "者"
    assert m["\ue535"] == "老"
    assert m["\ue52e"] == "0"
    assert m["\ue408"] == "o"


def test_screenshot_books_stored_wrong_healed():
    stored_titles = [
        "骇夜：我在恐怖游戏里暴富",
        "恐怖游戏：开局皮嫁骨吓哭全球！",
        "神通老",
        "全球死考：刚下刑场你让我夫考试",
    ]
    for stored_title, (true_title, _author, true_desc) in zip(
            stored_titles, SCREENSHOT_BOOKS):
        assert clean_ranking_text(stored_title) == true_title
        assert clean_ranking_text(true_desc) == true_desc


def test_screenshot_books_pua_encoded():
    assert clean_ranking_text("全球死考：刚下刑场你让我\ue4c5考试") == \
        "全球死考：刚下刑场你让我去考试"
    assert clean_ranking_text("神通\ue4c4") == "神通者"
    assert clean_ranking_text("\ue4b1妇") == "夫妇"


@pytest.mark.parametrize("text", [
    "夫妇", "夫妻", "夫君", "夫人", "丈夫", "大夫", "功夫", "农夫",
    "渔夫", "匹夫", "莽夫", "懦夫", "夫婿", "回夫家", "功夫考试",
    "大夫考试", "农夫上山", "想要夫人", "让我夫君做主", "成功去考试",
    "去妇产科", "战斗十万", "保护十万", "每人十万", "老婆", "老板",
    "法老", "十万火急", "骑士", "战士",
])
def test_normal_words_not_hurt(text):
    assert reconcile_text_encoding_artifacts(text) == text
    assert clean_ranking_text(text) == text


@pytest.mark.parametrize("wrong,right", [
    ("让我夫考试", "让我去考试"),
    ("叫他夫上学", "叫他去上学"),
    ("要夫了", "要去了"),
    ("不夫了", "不去了"),
    ("活下夫", "活下去"),
    ("走进夫", "走进去"),
    ("跑出夫", "跑出去"),
    ("神通老", "神通者"),
    ("身具骨老", "身具骨者"),
    ("穿越老", "穿越者"),
    ("龙骑十", "龙骑士"),
    ("勇十", "勇士"),
    ("7o年代", "70年代"),
    ("2o万", "20万"),
    ("第3o章", "第30章"),
    ("概率为o", "概率为0"),
])
def test_lookalike_corrections(wrong, right):
    assert reconcile_text_encoding_artifacts(wrong) == right


def test_other_platform_constructed_samples():
    samples = {
        "qidian": ("刚下刑场你让我夫考试", "刚下刑场你让我去考试"),
        "jjwxc": ("她让我夫参加宫宴", "她让我去参加宫宴"),
        "qimao": ("重生后他夫找前妻算账", "重生后他去找前妻算账"),
        "faloo": ("开局让我夫送外卖", "开局让我去送外卖"),
        "zhihu_yanyan": ("我夫看看他的手机", "我去看看他的手机"),
    }
    for platform, (text, expected) in samples.items():
        assert clean_ranking_text(text) == expected, platform


def test_stored_ranking_books_self_heal(tmp_path, monkeypatch):
    import app.core.paths as paths
    from app.services.font_sync_reconciler import reconcile_stored_ranking_books

    db_path = tmp_path / "crawler.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE ranking_books (id INTEGER PRIMARY KEY, name TEXT, "
        "author TEXT, category TEXT, sub_category TEXT, description TEXT, "
        "tags TEXT, last_chapter_title TEXT, status TEXT)")
    conn.execute(
        "CREATE TABLE daily_ranking_snapshots (id INTEGER PRIMARY KEY, "
        "title TEXT, author_name TEXT, synopsis TEXT, tags TEXT, "
        "category_name TEXT)")
    conn.execute(
        "INSERT INTO ranking_books VALUES (1, ?, '我爱吃猫片哇', '悬疑脑洞',"
        " '', ?, '[\"无限流\"]', '第3o章 让我夫考试', '连载中')",
        ("全球死考：刚下刑场你让我夫考试", "三千万考生被拉进地狱"))
    conn.execute(
        "INSERT INTO ranking_books VALUES (2, '功夫夫妇', '大夫', '都市',"
        " '', '农夫与渔夫', '[]', '第一章', '连载中')")
    conn.execute(
        "INSERT INTO daily_ranking_snapshots VALUES (1, ?, '天蚕土豆',"
        " '身具骨老', '[]', '传统玄幻')",
        ("神通老",))
    conn.commit()
    conn.close()

    monkeypatch.setattr(paths, "CRAWLER_DB_PATH", db_path)
    healed = reconcile_stored_ranking_books()
    assert healed == 2

    conn = sqlite3.connect(db_path)
    name, last_chapter = conn.execute(
        "SELECT name, last_chapter_title FROM ranking_books WHERE id=1"
    ).fetchone()
    assert name == "全球死考：刚下刑场你让我去考试"
    assert last_chapter == "第30章 让我去考试"
    name2 = conn.execute(
        "SELECT name FROM ranking_books WHERE id=2").fetchone()[0]
    assert name2 == "功夫夫妇"
    title, synopsis = conn.execute(
        "SELECT title, synopsis FROM daily_ranking_snapshots WHERE id=1"
    ).fetchone()
    assert title == "神通者"
    assert synopsis == "身具骨者"
    conn.close()
    assert reconcile_stored_ranking_books() == 0

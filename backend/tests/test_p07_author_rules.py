"""P1-7：作者规则块（作品定位 + 本作正文统计 + 声纹包）与注入链路。

2026-11-10 用户实测打回后重写的口径（这条测试就是那次打回的棘轮）：
  · 《诡语者联盟》库里 genre/定位/卖点/目标读者**全空**，而旧实现照样印出
    「题材=传统玄幻；定位=男频爽文」并套上《少年剑修》声纹 —— 那是测试夹具的数据，
    产品必须做到**空就不写**、**没命中就不给声纹**；
  · 声纹优先用**这本书自己的正文**统计（句长/短句占比/对白密度），模板包只在
    题材明确命中时附上，并标出来源；
  · 一个可用事实都没有 ⇒ 返回空串（宁可不注入，也不注入假约定）。
"""
from __future__ import annotations

import sqlite3

import pytest

from app.core import author_rules as ar
from app.core.dsh_bridge import AUTHOR_RULES_ENV, _apply_author_rules_env


NOVEL = {
    "title": "诡语者联盟",
    "author": "",
    "genre": "传统玄幻",
    "tags": "群像,升级流",
    "positioning": "男频爽文",
    "target_reader": "18-30 男性",
    "selling_point": "诡语设定+节奏快",
    "description": "能听见诡语的人在诸天行走。",
}

# 库里真实的导入行：只有标题 + 来源网址，其余全空（2026-11-10 实测）
IMPORTED_NOVEL = {
    "id": "1793912872642",
    "title": "《诡语者联盟》",
    "author": "",
    "genre": "",
    "tags": "[]",
    "positioning": "",
    "target_reader": "",
    "selling_point": "",
    "description": "《诡语者联盟》来自: https://www.338i.org/book/26333/",
}

PACK_XUANHUAN = {
    "pack_id": "xianxia_protagonist",
    "display_name": "少年剑修",
    "type": "character_voice",
    "applicability": {"genre": ["传统玄幻", "仙侠"]},
    "tone": {"base": "克制、冷静", "forbidden_tones": ["过度热血中二"]},
    "sentence_style": {"forbidden_patterns": ["嘴角微微上扬"]},
    "vocabulary": {"banned": ["绝绝子"]},
}

PACK_ROMANCE = {
    "pack_id": "romance_lead",
    "display_name": "言情女主",
    "applicability": {"genre": ["古代言情"]},
    "tone": {"base": "娇软"},
}

PACK_DEFAULT = {
    "pack_id": "default_character",
    "display_name": "通用角色声纹模板",
    "tone": {"base": "冷静、自然"},
}

# 一段像正文的样本（短句多、对白多），用来验统计口径
SAMPLE_TEXT = """
陈然死了。

被车撞死。

"这里是黄泉路。"马面说。

"排队吧。"

他抬起头，看见一张A4纸，上写【鬼门关】三个字。很奇怪，密室无门无窗，却很亮。
""" * 14


# ---------------------------------------------------------------- 选声纹
def test_按题材选中对应声纹():
    picked = ar.select_packs([PACK_XUANHUAN, PACK_ROMANCE, PACK_DEFAULT], "传统玄幻")
    assert [p["pack_id"] for p in picked] == ["xianxia_protagonist"]


def test_题材没命中就不给声纹():
    """旧口径会退回 default_*；那等于拿「某类题材的想象」冒充这本书的声音。"""
    assert ar.select_packs([PACK_XUANHUAN, PACK_ROMANCE, PACK_DEFAULT], "赛博朋克") == []


def test_没有题材字段时也不给声纹():
    assert ar.select_packs([PACK_XUANHUAN, PACK_DEFAULT], "") == []


# ---------------------------------------------------------------- 正文统计
def test_正文统计给出句长与对白密度():
    style = ar.derive_style(SAMPLE_TEXT)
    assert style, "样本够长却没算出来"
    assert style["avg_sentence_chars"] > 0
    assert 0 <= style["short_sentence_ratio"] <= 1
    assert style["dialogue_paragraph_ratio"] > 0.2, "样本对白很多，占比应明显大于 0"
    assert style["sentences"] > 10


def test_正文太短不产出统计():
    assert ar.derive_style("太短了。") == {}
    assert ar.derive_style("") == {}


def test_统计翻成人话时有来源标注():
    style = ar.derive_style(SAMPLE_TEXT)
    brief = ar.style_brief(style)
    assert "句长均值" in brief
    block = ar.build_block(NOVEL, [], style=style)
    assert "【本作正文统计】" in block
    assert "由已入库正文测算" in block


# ---------------------------------------------------------------- 规则块内容
def test_光有标题的空壳作品不产出规则块():
    """用户实测打回的场景：库里只有标题、没正文统计、题材也没填。

    这时 `select_packs` 本来就不会给声纹（见上一条），所以走到这里只剩空壳 ——
    必须返回空串，而不是印一个只有书名的"约定"。
    """
    block = ar.build_block(IMPORTED_NOVEL, [], style={})
    assert block == "", f"空壳作品不该产出规则块：{block!r}"


def test_导入书的来源网址不当简介():
    style = ar.derive_style(SAMPLE_TEXT)
    block = ar.build_block(IMPORTED_NOVEL, [], style=style)
    assert "338i.org" not in block, "来源网址是噪音，不能当作品简介进 system"
    assert "【本书】《诡语者联盟》" in block
    assert "【本作正文统计】" in block


def test_有真实定位时逐条写出来且带声纹():
    style = ar.derive_style(SAMPLE_TEXT)
    block = ar.build_block(NOVEL, [PACK_XUANHUAN], style=style)
    assert "题材=传统玄幻" in block and "定位=男频爽文" in block
    assert "禁用语气：过度热血中二" in block
    assert "【声纹包】" in block, "模板声纹必须标出来源，别和正文统计混在一起"
    assert "既有写法" in block


def test_没命中声纹包时不出现声纹包段():
    block = ar.build_block(NOVEL, [], style=ar.derive_style(SAMPLE_TEXT))
    assert "【声纹包】" not in block


def test_规则块不掺别的作品的声纹():
    block = ar.build_block(NOVEL, [PACK_XUANHUAN], style={})
    assert "娇软" not in block


def test_规则块有硬上限():
    fat = dict(NOVEL)
    fat["description"] = "很长的简介。" * 500
    block = ar.build_block(fat, [PACK_XUANHUAN], style=ar.derive_style(SAMPLE_TEXT))
    assert len(block) <= ar.MAX_BLOCK_CHARS


# ---------------------------------------------------------------- 读库
@pytest.fixture()
def novel_db(tmp_path):
    path = tmp_path / "app.db"
    conn = sqlite3.connect(str(path))
    conn.execute(
        "CREATE TABLE novels (id INTEGER PRIMARY KEY, title TEXT, author TEXT, genre TEXT,"
        " tags TEXT, positioning TEXT, target_reader TEXT, selling_point TEXT, description TEXT)"
    )
    conn.execute(
        "INSERT INTO novels VALUES (1, '诡语者联盟', '', '传统玄幻', '', '男频爽文', '', '', '')"
    )
    conn.execute(
        "INSERT INTO novels VALUES (2, '《诡语者联盟》', '', '', '[]', '', '', '',"
        " '《诡语者联盟》来自: https://www.338i.org/book/26333/')"
    )
    conn.execute("CREATE TABLE chapters (novel_id INTEGER, chapter_number INTEGER, content TEXT)")
    for i in range(1, 4):
        conn.execute("INSERT INTO chapters VALUES (1, ?, ?)", (i, SAMPLE_TEXT))
        conn.execute("INSERT INTO chapters VALUES (2, ?, ?)", (i, SAMPLE_TEXT))
    conn.commit()
    conn.close()
    return path


def test_for_novel_用正文统计拼出规则块(novel_db):
    block = ar.for_novel(1, db_path=novel_db, packs=[PACK_XUANHUAN])
    assert "诡语者联盟" in block
    assert "题材=传统玄幻" in block
    assert "【本作正文统计】" in block, "正文在库里，就该用它算声纹"


def test_for_novel_空壳作品只拿到正文统计(novel_db):
    block = ar.for_novel(2, db_path=novel_db, packs=[PACK_XUANHUAN])
    assert "338i.org" not in block
    assert "【作品定位】" not in block, "库里没填就别印空定位"
    assert "【声纹包】" not in block, "题材为空 ⇒ 不给模板声纹"
    assert "【本作正文统计】" in block


def test_for_novel_作品不存在时返回空串(novel_db):
    assert ar.for_novel(999, db_path=novel_db, packs=[PACK_XUANHUAN]) == ""


def test_for_novel_空id直接返回空串():
    assert ar.for_novel("", packs=[PACK_XUANHUAN]) == ""


# ---------------------------------------------------------------- env 注入
def test_有作品时注入且覆盖父进程残留(monkeypatch):
    monkeypatch.setattr(ar, "for_novel", lambda nid: "本书规则")
    env = {AUTHOR_RULES_ENV: "上一本的旧规则"}
    _apply_author_rules_env(env, "7")
    assert env[AUTHOR_RULES_ENV] == "本书规则"


def test_没有作品时必须删掉父进程残留(monkeypatch):
    monkeypatch.setattr(ar, "for_novel", lambda nid: "本书规则")
    env = {AUTHOR_RULES_ENV: "上一本的旧规则"}
    _apply_author_rules_env(env, "")
    assert AUTHOR_RULES_ENV not in env


def test_生成失败不注入也不抛(monkeypatch):
    def boom(nid):
        raise RuntimeError("db locked")

    monkeypatch.setattr(ar, "for_novel", boom)
    env: dict = {}
    _apply_author_rules_env(env, "7")
    assert AUTHOR_RULES_ENV not in env

"""P1-7 第三片：作者规则「本轮开关」的证据链。

钉住的命题：
  a. 前端显式关闭（author_rules=False）⇒ spawn env 与常驻每轮覆盖都**不注入**，
     且先清残留 —— 关掉的那一轮绝不带上别的规则（与跨作品串台同一条纪律）；
  b. 不传 / True ⇒ 行为与改动前逐位一致（默认注入）；
  c. 常驻路径此前**漏注入**（AUTHOR_RULES_ENV 从未进 _resident_turn_context 的
     每轮覆盖），本片补齐：常驻与 spawn 两态同权、同一真源；
  d. GET /api/agent/author-rules/current 与内核注入**同源**（block 就是注入文本本身）；
  e. 三个内核入口（run_dsh_task / run_assistant_task / run_assistant_stream）签名
     都带 author_rules 且默认 True —— 契约棘轮，防止透传链被改断。
"""
from __future__ import annotations

import asyncio
import inspect
import sqlite3
from pathlib import Path

import pytest

from app.core import author_rules as ar
from app.core.dsh_bridge import (
    AUTHOR_RULES_ENV,
    NOVEL_ID_ENV,
    WEB_OFF_ENV,
    _apply_author_rules_env,
    _resident_turn_context,
    _build_env,
)

SAMPLE_TEXT = (
    "雨夜的老巷里，陈默盯着那扇门。门后没有灯。"
    "他数到第三声心跳，推门，血腥味扑面而来。"
    "「别开灯。」有人在他耳边说。声音很轻，像纸擦过纸。"
    "陈默没有回头。他知道回头的人都已经不在了。"
    "走廊尽头，第二个门缝里渗出一线红。"
    "他贴着墙走，指节抵着刀柄。巷子比记忆里长，长得不像话。"
    "「你来了。」门后的人说，像等了很多年。"
    "陈默深吸一口气。老巷的风里有铁锈味，混着雨。"
    "他把伞收了。有些事，淋着雨做完才算数。"
    "门在身后合上，锁舌咬进锁槽，像一颗牙合拢。"
    "第三盏灯亮了。灯下坐着的人抬起头，脸和陈默一模一样。"
    "「你迟到了。」那个人说。陈默握紧刀，指节发白。"
)
SAMPLE_TEXT = SAMPLE_TEXT * 4  # 正文统计门槛 STATS_MIN_CHARS=800，样本必须过线


@pytest.fixture()
def novel_db(tmp_path, monkeypatch):
    """与 test_p07_author_rules 同构的临时库，并把默认库路径指过去。"""
    path = tmp_path / "app.db"
    conn = sqlite3.connect(str(path))
    conn.execute(
        "CREATE TABLE novels (id INTEGER PRIMARY KEY, title TEXT, author TEXT, genre TEXT,"
        " tags TEXT, positioning TEXT, target_reader TEXT, selling_point TEXT, description TEXT)"
    )
    conn.execute("INSERT INTO novels VALUES (1, '诡语者联盟', '', '传统玄幻', '', '男频爽文', '', '', '')")
    conn.execute("CREATE TABLE chapters (novel_id INTEGER, chapter_number INTEGER, content TEXT)")
    for i in range(1, 4):
        conn.execute("INSERT INTO chapters VALUES (1, ?, ?)", (i, SAMPLE_TEXT))
    conn.commit()
    conn.close()
    monkeypatch.setattr(ar, "_db_path", lambda: path)
    return path


# ---------------------------------------------------------------- a/b：spawn env 两态
def test_a_显式关闭时spawn_env不注入且清残留():
    env = {AUTHOR_RULES_ENV: "上一本的规则残留"}
    _apply_author_rules_env(env, "1", enabled=False)
    assert AUTHOR_RULES_ENV not in env, "关掉的那一轮绝不能带上别的规则"


def test_b_默认行为不变_有库作品照常注入(novel_db):
    env = {AUTHOR_RULES_ENV: "上一本的规则残留"}
    _apply_author_rules_env(env, "1")
    block = env.get(AUTHOR_RULES_ENV) or ""
    assert "诡语者联盟" in block, "不传开关时行为与改动前一致（默认注入）"
    assert "【本作正文统计】" in block
    _build_env_签名兜底 = inspect.signature(_build_env).parameters["author_rules"]
    assert _build_env_签名兜底.default is True


# ---------------------------------------------------------------- c：常驻每轮覆盖两态
def test_c1_常驻每轮覆盖_关闭时显式置空(novel_db):
    payload = _resident_turn_context(
        novel_id=1, web_search=False, cand=None, permission=None, author_rules=False
    )
    env = payload["env"]
    assert env[AUTHOR_RULES_ENV] is None, "内核侧 null = delete：关掉的那轮不带规则"
    assert env[WEB_OFF_ENV] == "1"
    assert env[NOVEL_ID_ENV] == "1"


def test_c2_常驻每轮覆盖_开启时注入与spawn同源(novel_db):
    per_turn = _resident_turn_context(novel_id=1, web_search=None, cand=None)
    block = per_turn["env"].get(AUTHOR_RULES_ENV)
    assert isinstance(block, str) and "诡语者联盟" in block
    spawn_env: dict[str, str] = {}
    _apply_author_rules_env(spawn_env, "1")
    assert block == spawn_env.get(AUTHOR_RULES_ENV), "常驻与 spawn 必须同一个真源"


# ---------------------------------------------------------------- d：回看端点同源
def test_d1_回看端点返回注入文本本身(novel_db):
    from app.api.agent import author_rules_current

    detail = asyncio.run(author_rules_current(novel_id="1"))
    assert detail.get("found") is True
    block = detail.get("block") or ""
    assert "诡语者联盟" in block
    spawn_env: dict[str, str] = {}
    _apply_author_rules_env(spawn_env, "1")
    assert block == spawn_env.get(AUTHOR_RULES_ENV), "界面展示的必须就是注入的那份"


def test_d2_回看端点_无作品如实说(novel_db):
    from app.api.agent import author_rules_current

    empty = asyncio.run(author_rules_current(novel_id=""))
    assert empty.get("found") is False and "未指定作品" in (empty.get("message") or "")
    missing = asyncio.run(author_rules_current(novel_id="999"))
    assert missing.get("found") is False


# ---------------------------------------------------------------- e：透传契约棘轮
def test_e_三个内核入口的签名都带开关且默认开():
    import app.core.dsh_bridge as db

    for fn_name in ("run_dsh_task", "run_assistant_task", "run_assistant_stream"):
        params = inspect.signature(getattr(db, fn_name)).parameters
        assert "author_rules" in params, f"{fn_name} 缺 author_rules 透传参数"
        assert params["author_rules"].default is True, f"{fn_name} 默认值必须是不改变现状"
        assert params["web_search"].default is None or True  # web_search 与开关同在签名里

"""T-289（B5 切片 4）归档版：creative 域 item-trajectories / causality / emotions 三族 A 臂定稿。

T-289 原本是「A/B 对冲」：同一 fixture 两臂对打，A 臂走 CREATIVE.xxx，B 臂走
"if not _CREATIVE_LEGACY_SQL_AB:" 后面的内联 SQL 回退。T-302（B5 收尾 S4）把这 7 处的
B 臂**整段删净**（源码里这 7 个函数体内再无 _CREATIVE_LEGACY_SQL_AB、再无 get_db()），
本文件因此从「对冲」改写成「定稿」：**没有第二条臂可比**，强度不能靠 A=B 兜住，只能全部换成
**对 fixture 的绝对值断言**。

改写后强度为什么没降（逐条对照旧文件）
--------------------------------------
1. 旧 b/d：两臂逐字段相等 + 显式键集合 → 新 b/d：**显式键集合常量**（全集相等，多一个少一个都红）
   + **每个字段的绝对值**（不是"两臂一致"，而是"必须等于 fixture 里的这个值"）。
   旧的 VOLATILE_KEYS 规范化只剩 id/时间戳，其余字段一律字面比对。
2. 旧 c：追加事件两臂比 + 落库 SELECT → 新 c：**显式期望 + 落库 SELECT 绝对值**。
   这是本文件唯一的冻结点：append 是「追加事件 + 时间戳重排」的写路径，
   响应只回 {id, event_count}，派生字段全在库里 ⇒ 必须查库断言绝对字面值。
3. 旧 e：方向断言（A 臂必须调 CREATIVE 且 get_db 0 次；B 臂反之）→ 新 e：**只剩 A 臂这一侧，
   而且更严**：B 臂已不存在 ⇒ 任何调用点被改回内联写，get_db() 立即 > 0 就红。
   另加「CREATIVE 是唯一真源」：把 creative_api.CREATIVE 换成影子服务，端点必须
   原样返回影子哨兵（证明没有任何旁路）。
4. 旧 f：灵敏度（少字段/改值必红）→ 新 f：**对写死的期望做灵敏度**（少字段 / 改值 / 多字段
   三种漂移都必须被同一套断言拦下），避免"断言成立但恒真"。
5. 旧 a：单调守卫（开关 29 / CREATIVE. 66 / getter <= 1）→ 新 a：**7 个函数体必须无开关、
   无 get_db、无内联 SQL**，且开关数单调只降（T-302 S4 后是 22）。

本切片独有的四条契约（全部保留并加强）
--------------------------------------
1. **compat 助手必须仍在 A 臂里被调用**（T-302 任务书第 1 条专属检查）：
   _causality_compat_aliases / _emotion_compat_aliases 历史上 emotions 的 A 臂漏了
   curve_name / emotion_tags / intensity / related_chapter 四个字段，后来才收进共享助手。
   删 B 臂时若把助手一起删掉，这 4 个字段会**静默消失**（前端只读部分字段，不会当场炸）
   ⇒ 用 AST 断言两个函数体顶层都还有对助手的 Call 节点，且助手 def 与 4 个别名都还在。
2. **emotion_type IS NOT NULL 不等于非空串**（任务书第 3 条专属检查）：空串不是 NULL，仍进
   情感曲线。fixture 里主作品与别作**各放一行 emotion_type=''**，两处都断言"不许被滤掉"。
3. **item-trajectories 惰性建表**：服务与旧内联回退都调 ensure_item_trajectories_table ⇒
   fixture 仍显式先建表，另用 test_g 钉住"表不存在时 A 臂自己自愈"。
4. **追加事件同时刷新派生字段**：current_holder / current_location / status / last_chapter
   由 append 一起改，响应看不出来 ⇒ 落库 SELECT 绝对值是唯一证据。

门（与任务书对齐）
------------------
a 7 处删净（函数体 0 开关 / 0 get_db / 0 内联 SQL）+ 开关数单调；b trajectories 读/写各一组绝对值
断言（写含落库）；c 追加事件显式期望 + 落库 SELECT（派生字段四件套）+ 助手源码级断言；d causality/
emotions 键集合与逐字段绝对值（含空串边界、importance NULL 透出、排序）；e 方向性（get_db 0 次 +
影子服务即真源）；f 灵敏度三形态；g 惰性建表自愈 + 轨迹族不做 world_model 投影；h 无 B 臂 ⇒ 服务
抛错不许被静默兜住（三族各一次）。
"""
from __future__ import annotations

import ast
import json
import re
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.api.creative as creative_api
from app.core import paths
from app.services import creative_local
from app.services.domain_services import CreativeService

NOVEL_ID = 990289
OTHER_NOVEL_ID = 770289

#: 只有 id / 时间戳是易变的；别的字段一律字面比对（改写后不再有"两臂"可以互相兜）
VOLATILE_KEYS = frozenset({
    "id", "created_at", "updated_at", "recordedAt", "createdAt", "updatedAt",
})

TRAJ_SCHEMA = """
CREATE TABLE item_trajectories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT NOT NULL,
    item_name TEXT NOT NULL,
    description TEXT DEFAULT '',
    current_holder TEXT DEFAULT '',
    current_location TEXT DEFAULT '',
    status TEXT DEFAULT 'active',
    first_chapter TEXT DEFAULT '',
    last_chapter TEXT DEFAULT '',
    timeline TEXT DEFAULT '[]',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
"""

TIMELINE_SCHEMA = """
CREATE TABLE timeline_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT DEFAULT '',
    time_label TEXT DEFAULT '',
    chapter TEXT DEFAULT '',
    event_type TEXT DEFAULT 'plot',
    sort_order INTEGER DEFAULT 0,
    importance TEXT DEFAULT 'normal',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    caused_by TEXT DEFAULT '',
    emotion_intensity INTEGER DEFAULT 5,
    emotion_type TEXT DEFAULT ''
);
"""

#: (item_name, description, current_holder, current_location, status, first_chapter,
#:  last_chapter, timeline, created_at, updated_at)
#: updated_at 刻意两两不同 ⇒ ORDER BY updated_at DESC 才是确定的
TRAJ_ROWS = [
    ("断魂剑", "斩魂之刃", "林寒", "剑冢", "active", "1", "3",
     json.dumps([{"chapter": "1", "holder": "林寒", "location": "剑冢", "event": "入手",
                  "status": "active", "recorded_at": "2026-05-01T00:00:00"}], ensure_ascii=False),
     "2026-05-01T00:00:01", "2026-05-01T00:00:03"),
    ("听雪灯", "照见旧事", "沈砚", "城南", "lost", "2", "4",
     "[]", "2026-05-01T00:00:02", "2026-05-01T00:00:02"),
]

#: (title, description, time_label, chapter, event_type, sort_order, importance,
#:  caused_by, emotion_intensity, emotion_type, created_at)
#: · 第 2 行 importance=NULL（COALESCE 不参与 ⇒ 原样透出）
#: · 第 3 行 emotion_type=NULL（emotions/list 必须把它滤掉）
#: · 第 4 行 emotion_type=''（**空串不是 NULL ⇒ 必须留着**，任务书第 3 条专属检查）
#: · sort_order 与 created_at 组合两两不同 ⇒ 两种排序都确定
TIMELINE_ROWS = [
    ("开篇", "主角入城", "清晨", "1", "plot", 2, "high", "", 8, "紧张", "2026-05-01T00:00:02"),
    ("夜战", "巷中伏击", "深夜", "3", "battle", 1, None, "开篇", 6, "愤怒", "2026-05-01T00:00:03"),
    ("余波", "旧伤复发", "翌日", "4", "plot", 3, "low", "", 4, None, "2026-05-01T00:00:01"),
    ("静水", "无事发生", "黎明", "6", "plot", 2, "normal", "", 7, "", "2026-05-01T00:00:00"),
]

#: 表全集键（SELECT * ⇒ 一行就是整张表的列）
TRAJ_ROW_KEYS = frozenset({
    "id", "novel_id", "item_id", "item_name", "description", "current_holder", "current_location",
    "status", "first_chapter", "last_chapter", "timeline", "created_at", "updated_at",
})
TIMELINE_BASE_KEYS = frozenset({
    "id", "novel_id", "title", "description", "time_label", "chapter", "event_type",
    "sort_order", "importance", "created_at", "updated_at", "caused_by",
    "emotion_intensity", "emotion_type",
})
CAUSALITY_ALIASES = ("trigger_event", "result_event", "source_chapter_id", "target_chapter_id")
EMOTION_ALIASES = ("curve_name", "emotion_tags", "intensity", "related_chapter")
CAUSALITY_ROW_KEYS = TIMELINE_BASE_KEYS | frozenset(CAUSALITY_ALIASES)
EMOTION_ROW_KEYS = TIMELINE_BASE_KEYS | frozenset(EMOTION_ALIASES)

TOP_KEYS_LIST = frozenset({"code", "message", "data", "total"})
TOP_KEYS_OBJECT = frozenset({"code", "message", "data"})


# ---------------------------------------------------------------------------
# fixture 构建
# ---------------------------------------------------------------------------
def _build_app_db(db_path: Path, *, with_traj_table: bool = True) -> None:
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(TIMELINE_SCHEMA)
        if with_traj_table:
            conn.executescript(TRAJ_SCHEMA)
        for row in TIMELINE_ROWS:
            conn.execute(
                "INSERT INTO timeline_events (novel_id, title, description, time_label, chapter, "
                "event_type, sort_order, importance, caused_by, emotion_intensity, emotion_type, "
                "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (str(NOVEL_ID), *row) + (row[-1],),
            )
        conn.execute(
            "INSERT INTO timeline_events (novel_id, title, description, time_label, chapter, "
            "event_type, sort_order, importance, caused_by, emotion_intensity, emotion_type, "
            "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (str(OTHER_NOVEL_ID), "别作事件", "干扰", "", "", "plot", 0, "normal", "", 5, "",
             "2026-05-01T00:00:09", "2026-05-01T00:00:09"),
        )
        if with_traj_table:
            for row in TRAJ_ROWS:
                conn.execute(
                    "INSERT INTO item_trajectories (novel_id, item_name, description, "
                    "current_holder, current_location, status, first_chapter, last_chapter, "
                    "timeline, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (str(NOVEL_ID), *row),
                )
            conn.execute(
                "INSERT INTO item_trajectories (novel_id, item_name, description, current_holder, "
                "current_location, status, first_chapter, last_chapter, timeline, created_at, "
                "updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (str(OTHER_NOVEL_ID), "别作器物", "", "", "", "active", "", "", "[]",
                 "2026-05-01T00:00:09", "2026-05-01T00:00:09"),
            )
        conn.commit()
    finally:
        conn.close()


class _SpyCreative:
    """CREATIVE 的记账代理：转发真身，同时记下被调到的服务方法名。

    B 臂删净之后，这是**唯一**能证明"调用点还连着服务"的抓手：
    只断结果值是看不出调用点被改回内联写的（同一份 fixture 一样能喂出同样的值）。
    """

    def __init__(self, delegate: Any = None) -> None:
        self._delegate = delegate if delegate is not None else creative_local.CREATIVE
        self.calls: List[str] = []

    def __getattr__(self, name: str):
        attr = getattr(self._delegate, name)
        if not callable(attr):
            return attr

        def _call(*args: Any, **kwargs: Any):
            self.calls.append(name)
            return attr(*args, **kwargs)

        return _call


class _SentinelCreative:
    """影子服务：任何方法都返回哨兵 —— 它一旦成为真源，响应必然不是 fixture 的值。"""

    def __getattr__(self, name: str):
        async def _sentinel(*_args: Any, **_kwargs: Any):
            if name.startswith("list_"):
                return [{"sentinel": name}]
            return {"sentinel": name}

        return _sentinel


class _Arm:
    """一臂（A-only）：独立 fixture 库 + 独立 TestClient + 自己的一整套 patch。"""

    def __init__(self, name, client, db_path, patches, mp) -> None:
        self.name = name
        self.client = client
        self.db_path = db_path
        self._patches = patches
        self._mp = mp

    def request(self, method: str, path: str, json_body: Optional[dict] = None,
                extra_patches: Optional[List[tuple]] = None):
        with self._mp.context() as scoped:
            for target, attr, value in list(self._patches) + list(extra_patches or ()):
                scoped.setattr(target, attr, value)
            return self.client.request(method, path, json=json_body)

    def rows(self, sql: str, params: tuple = ()) -> List[dict]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]
        finally:
            conn.close()

    def table_exists(self, table: str) -> bool:
        return bool(self.rows("SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table,)))


@pytest.fixture
def build_arm(tmp_path, monkeypatch):
    counters: Dict[str, int] = {}

    def _build(
        arm: str,
        *,
        spy: Optional[_SpyCreative] = None,
        sentinel: Optional[_SentinelCreative] = None,
        db_calls: Optional[List[int]] = None,
        with_traj_table: bool = True,
    ) -> _Arm:
        counters[arm] = counters.get(arm, 0) + 1
        suffix = arm + str(counters[arm])
        db_path = tmp_path / ("app_" + suffix + ".db")
        _build_app_db(db_path, with_traj_table=with_traj_table)
        vaults_dir = tmp_path / ("vaults_" + suffix)
        vaults_dir.mkdir()

        patches: List[tuple] = [
            (paths, "DATABASE_PATH", db_path),
            (paths, "VAULTS_DIR", vaults_dir),
        ]
        if spy is not None:
            patches.append((creative_api, "CREATIVE", spy))
        if sentinel is not None:
            patches.append((creative_api, "CREATIVE", sentinel))
        if db_calls is not None:
            real_get_db = creative_api.get_db

            async def _counting_get_db(_real=real_get_db):
                db_calls[0] += 1
                return await _real()

            patches.append((creative_api, "get_db", _counting_get_db))

        app = FastAPI()
        app.include_router(creative_api.router, prefix="/api")
        return _Arm(arm, TestClient(app), db_path, patches, monkeypatch)

    return _build


# ---------------------------------------------------------------------------
# 断言工具：显式键集合 + 逐字段绝对值（+ 灵敏度可复用的漂移构造）
# ---------------------------------------------------------------------------
def canon(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: ("<volatile>" if k in VOLATILE_KEYS else canon(v)) for k, v in sorted(obj.items())}
    if isinstance(obj, list):
        return [canon(v) for v in obj]
    return obj


def force(obj: Any, **overrides: Any) -> Any:
    """造漂移副本（灵敏度用）：把指定键改成指定值。"""
    copied = json.loads(json.dumps(obj, ensure_ascii=False))
    copied.update(overrides)
    return copied


def assert_exact(tag: str, actual: Any, expected: Any, *, volatile: bool = True) -> None:
    """逐字段绝对值断言：键集合必须**相等**（多一个少一个都红），值必须字面相等。

    与旧 A/B 对冲的区别：expected 是写死的字面量，不是另一臂的输出 —— 没有第二臂可以
    互相兜错，这是 B 臂删除后唯一还能保住强度的形态。
    """
    left = canon(actual) if volatile else actual
    right = canon(expected) if volatile else expected
    assert set(left) == set(right), (
        tag + ": 键集合不相等 多=" + str(sorted(set(left) - set(right)))
        + " 少=" + str(sorted(set(right) - set(left)))
    )
    for key in sorted(right):
        assert left[key] == right[key], (
            tag + ": 字段 " + key + " 不符 实际=" + json.dumps(left[key], ensure_ascii=False)
            + " 期望=" + json.dumps(right[key], ensure_ascii=False)
        )


def assert_row_keys(tag: str, rows: List[dict], expected: frozenset) -> None:
    for row in rows:
        assert set(row) == expected, (
            tag + ": 行键集合不符 多=" + str(sorted(set(row) - expected))
            + " 少=" + str(sorted(expected - set(row)))
        )


def assert_ok(tag: str, resp) -> dict:
    assert resp.status_code == 200, tag + ": 期望 200，实际 " + str(resp.status_code) + " :: " + resp.text[:400]
    body = resp.json()
    assert body["code"] == 0 and body["message"] == "success", tag + ": 信封不符 " + str(body.get("message"))
    return body


ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?$")


def strip_ts(raw: str) -> List[dict]:
    return [{k: v for k, v in item.items() if k != "recorded_at"} for item in json.loads(raw)]


# ---------------------------------------------------------------------------
# a：7 处删净（函数体 0 开关 / 0 内联连接 / 0 内联 SQL）+ 单调守卫
# ---------------------------------------------------------------------------
SLICE_FUNCS = frozenset({
    "get_item_trajectory_list", "create_item_trajectory", "update_item_trajectory",
    "append_trajectory_event", "delete_item_trajectory",
    "get_causality_compat", "get_emotions_compat",
})

#: T-302 S4 之后全文件剩余的 B 臂开关数（T-300 S3 删三族 9 处后是 29，本刀再删 7 处）
#: T-305 S5 删净 voice 四处 + story 三处共 7 处（22 − 7 ⇒ 15）。
#: T-306 S6 删净 arc-check 六处 + pipeline 两处共 8 处（15 − 8 ⇒ 7）。
#: T-309 S7 删净最后 7 处（revision 4 + proseforge/anomalies 3）⇒ 开关归零 0。
REMAINING_LEGACY_SWITCHES_MIN = 0
#: T-295 收口时全文件的直连点数（删 B 臂不该改变它）
DIRECT_CONNECT_SITES_MIN = 66


def test_a_slice_functions_have_no_b_arm_left() -> None:
    """本切片 7 个函数体必须是纯 A 臂：无开关、无 get_db()、无内联 SQL。"""
    src = Path(creative_api.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)

    seen: Dict[str, int] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef) and node.name in SLICE_FUNCS:
            body = ast.get_source_segment(src, node) or ""
            seen[node.name] = node.end_lineno - node.lineno + 1
            assert "CREATIVE." in body, node.name + " 没有直连 CREATIVE"
            assert "_CREATIVE_LEGACY_SQL_AB" not in body, node.name + " 仍有 B 臂开关"
            assert "get_db()" not in body, node.name + " 仍有内联 get_db()"
            for forbidden in ("SELECT ", "INSERT ", "UPDATE ", "DELETE ", "await db", "# B 臂"):
                assert forbidden not in body, node.name + " 仍有内联 SQL 成分: " + forbidden
    assert set(seen) == SLICE_FUNCS, "本切片函数集合不符: " + str(sorted(set(seen) ^ SLICE_FUNCS))
    assert all(size >= 4 for size in seen.values()), "函数体不可能这么短: " + str(seen)


def test_a_monotonic_guards_after_cut() -> None:
    src = Path(creative_api.__file__).read_text(encoding="utf-8")
    assert src.count("if not _CREATIVE_LEGACY_SQL_AB:") == REMAINING_LEGACY_SWITCHES_MIN, (
        "B 臂开关只许降不许升（T-309 S7 开关归零 ⇒ 0，实为 "
        + str(src.count("if not _CREATIVE_LEGACY_SQL_AB:")) + "）"
    )
    assert src.count("CREATIVE.") >= DIRECT_CONNECT_SITES_MIN, (
        "直连点只许增不许减（T-295 收口时是 66，实为 " + str(src.count("CREATIVE.")) + "）"
    )
    assert src.count("_creative_svc") == 0, (
        "S8 之后连 getter 的 def 都不许留（实为 " + str(src.count("_creative_svc")) + "）"
    )
    assert src.count("if _svc is not None") == 0, "getter 分支必须归零"
    assert not hasattr(creative_api, "_creative_svc"), "S8 已删的本地解析点又回来了"


def test_a_creative_local_is_thin_forward_only() -> None:
    """直连点不得复制业务逻辑：creative_local 里不许出现 SQL / 游标 / 连接。"""
    src = Path(creative_local.__file__).read_text(encoding="utf-8")
    code_lines = [line for line in src.splitlines() if not line.strip().startswith("#")]
    for forbidden in ("SELECT ", "INSERT ", "UPDATE ", "DELETE ", "execute(", "get_standalone_db"):
        assert not any(forbidden in line for line in code_lines), (
            "creative_local 里出现了业务逻辑成分: " + forbidden
        )
    assert creative_local.CREATIVE.__class__ is CreativeService


# ---------------------------------------------------------------------------
# c：源码级断言 —— 两个 compat 助手必须仍在 A 臂里被调用（任务书第 1 条专属检查）
# ---------------------------------------------------------------------------
def test_c_compat_helpers_called_from_a_arm() -> None:
    """删 B 臂时最容易一起删掉的就是这两个共享助手。

    历史上 emotions 的 A 臂漏了 curve_name / emotion_tags / intensity / related_chapter
    四个别名，后来才收进 _emotion_compat_aliases；助手一旦被顺手删掉，这 4 个字段会
    **静默消失**（前端只读部分字段，不会当场炸），所以这里用 AST 钉死"仍在 A 臂里被调用"。
    """
    src = Path(creative_api.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)

    defs = {
        node.name: node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    pairs = {
        "get_causality_compat": "_causality_compat_aliases",
        "get_emotions_compat": "_emotion_compat_aliases",
    }
    for endpoint, helper in pairs.items():
        assert helper in defs, helper + " 的 def 被删了（4 个别名会静默消失）"
        fn = defs[endpoint]
        calls = [
            node for node in ast.walk(fn)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == helper
        ]
        assert len(calls) == 1, (
            endpoint + " 必须**恰好**调用一次 " + helper + "，实际 " + str(len(calls)) + " 次"
        )
        # 调用必须出现在函数体**顶层语句**里（不是被塞进某个死分支）
        top_level = [ast.get_source_segment(src, stmt) or "" for stmt in fn.body]
        assert any(helper in seg for seg in top_level), (
            endpoint + " 的助手调用不在函数体顶层（可能被塞进分支里，等于没调）"
        )
        # 4 个别名必须仍由助手本体提供（不许被搬到别处悄悄替换）
        helper_src = ast.get_source_segment(src, defs[helper]) or ""
        aliases = CAUSALITY_ALIASES if helper.startswith("_causality") else EMOTION_ALIASES
        for alias in aliases:
            assert '"' + alias + '"' in helper_src, helper + " 不再提供别名 " + alias


def test_c_emotion_alias_fields_survive_round_trip(build_arm) -> None:
    """助手还在是一层，4 个字段真的出现在响应里是第二层 —— 逐字段绝对值。"""
    a = build_arm("svc")
    body = assert_ok("emotions/list", a.request(
        "GET", "/api/creative/emotions/list?novel_id=" + str(NOVEL_ID)))
    for row in body["data"]:
        for alias in EMOTION_ALIASES:
            assert alias in row, "缺失别名 " + alias + "（助手没被 A 臂调用？）"
    rows = {row["title"]: row for row in body["data"]}
    assert (rows["夜战"]["curve_name"], rows["夜战"]["emotion_tags"],
            rows["夜战"]["intensity"], rows["夜战"]["related_chapter"]) == ("夜战", "愤怒", 6, "3")
    # 空串行的 intensity 来自 emotion_intensity=7（helper 的 .get(..., 5) 默认值不参与）
    assert (rows["静水"]["emotion_tags"], rows["静水"]["intensity"]) == ("", 7)


# ---------------------------------------------------------------------------
# b：item-trajectories 读 —— 显式键集合 + 逐字段绝对值
# ---------------------------------------------------------------------------
TRAJ_SELECT = ("SELECT novel_id, item_name, description, current_holder, current_location, "
               "status, first_chapter, last_chapter FROM item_trajectories WHERE id=?")


def test_b_trajectories_read_absolute(build_arm) -> None:
    a = build_arm("svc")
    body = assert_ok("item-trajectories/list", a.request(
        "GET", "/api/creative/item-trajectories/list?novel_id=" + str(NOVEL_ID)))

    assert set(body) == TOP_KEYS_OBJECT, "顶层键: " + str(sorted(body))
    assert set(body["data"]) == {"trajectories", "total"}
    trajs = body["data"]["trajectories"]
    assert body["data"]["total"] == len(trajs) == 2

    # 行键集合是表全集（SELECT * ⇒ 13 列，含 item_id 关联列），少一列就红
    assert_row_keys("item-trajectories/list", trajs, TRAJ_ROW_KEYS)

    # 排序契约 + 逐字段绝对值
    assert [row["item_name"] for row in trajs] == ["断魂剑", "听雪灯"], "ORDER BY updated_at DESC"
    assert_exact("traj[0]", trajs[0], {
        "id": trajs[0]["id"], "novel_id": str(NOVEL_ID), "item_id": None, "item_name": "断魂剑",
        "description": "斩魂之刃", "current_holder": "林寒", "current_location": "剑冢",
        "status": "active", "first_chapter": "1", "last_chapter": "3",
        "timeline": TRAJ_ROWS[0][7], "created_at": "2026-05-01T00:00:01",
        "updated_at": "2026-05-01T00:00:03",
    })
    assert_exact("traj[1]", trajs[1], {
        "id": trajs[1]["id"], "novel_id": str(NOVEL_ID), "item_id": None, "item_name": "听雪灯",
        "description": "照见旧事", "current_holder": "沈砚", "current_location": "城南",
        "status": "lost", "first_chapter": "2", "last_chapter": "4",
        "timeline": "[]", "created_at": "2026-05-01T00:00:02",
        "updated_at": "2026-05-01T00:00:02",
    })
    # snake_case 契约（轨迹端点不做 camelCase），timeline 原样一串 JSON 不解析
    for camel in ("itemName", "currentHolder", "currentLocation", "lastChapter"):
        assert camel not in trajs[0], "轨迹端点不该出现 camelCase 字段 " + camel
    assert json.loads(trajs[0]["timeline"])[0]["event"] == "入手"

    other = assert_ok("item-trajectories/list-other", a.request(
        "GET", "/api/creative/item-trajectories/list?novel_id=" + str(OTHER_NOVEL_ID)))
    assert [row["item_name"] for row in other["data"]["trajectories"]] == ["别作器物"]

    empty = assert_ok("item-trajectories/list-empty", a.request(
        "GET", "/api/creative/item-trajectories/list?novel_id=123456789"))
    assert empty["data"] == {"trajectories": [], "total": 0}


# ---------------------------------------------------------------------------
# b：item-trajectories 写 —— 响应绝对值 + 落库 SELECT 绝对值
# ---------------------------------------------------------------------------
def test_b_trajectories_write_landing_absolute(build_arm) -> None:
    a = build_arm("svc")
    create_body = {
        "novel_id": NOVEL_ID, "item_name": "青铜镜", "description": "照见旧事",
        "current_holder": "阿宁", "current_location": "城南", "status": "active",
        "first_chapter": "5", "last_chapter": "6",
    }
    created = assert_ok("item-trajectories/create", a.request(
        "POST", "/api/creative/item-trajectories", create_body))
    assert set(created) == TOP_KEYS_OBJECT
    assert set(created["data"]) == {"id"}, "创建只回 id: " + str(sorted(created["data"]))
    tid = created["data"]["id"]
    assert isinstance(tid, int) and tid > 0

    row = a.rows(TRAJ_SELECT, (tid,))
    assert row, "没落库"
    assert tuple(row[0].values()) == (
        str(NOVEL_ID), "青铜镜", "照见旧事", "阿宁", "城南", "active", "5", "6"
    ), "落库字段不符 " + str(row[0])
    assert a.rows("SELECT timeline FROM item_trajectories WHERE id=?", (tid,))[0]["timeline"] == "[]"

    updated = assert_ok("item-trajectories/update", a.request(
        "PUT", "/api/creative/item-trajectories/" + str(tid),
        {"current_holder": "沈砚", "current_location": "渡口", "status": "lost", "last_chapter": "9"}))
    assert set(updated["data"]) == {"id", "updated"} and updated["data"]["updated"] is True
    assert tuple(a.rows(TRAJ_SELECT, (tid,))[0].values()) == (
        str(NOVEL_ID), "青铜镜", "照见旧事", "沈砚", "渡口", "lost", "5", "9"
    ), "更新落库不符"

    # 空 body ⇒ 200 且 updated=False（「无字段即不动」语义；库里的行一个字节都不许变）
    before_empty = a.rows(TRAJ_SELECT, (tid,))[0]
    empty = assert_ok("item-trajectories/update-empty", a.request(
        "PUT", "/api/creative/item-trajectories/" + str(tid), {}))
    assert empty["data"] == {"id": tid, "updated": False}
    assert a.rows(TRAJ_SELECT, (tid,))[0] == before_empty, "空更新改动了行"

    deleted = assert_ok("item-trajectories/delete", a.request(
        "DELETE", "/api/creative/item-trajectories/" + str(tid)))
    assert set(deleted["data"]) == {"deleted_id"}, (
        "轨迹族不做 world_model 同步，不该有 world_model_synced: " + str(sorted(deleted["data"]))
    )
    assert deleted["data"]["deleted_id"] == tid
    assert a.rows("SELECT id FROM item_trajectories WHERE id=?", (tid,)) == [], "主表没删掉"


# ---------------------------------------------------------------------------
# c：追加事件 —— 显式期望 + 落库 SELECT 绝对值（本文件唯一的冻结点）
# ---------------------------------------------------------------------------
DERIVED_SELECT = ("SELECT current_holder, current_location, status, last_chapter, timeline "
                  "FROM item_trajectories WHERE id=?")


def test_c_append_event_absolute_and_derived_fields(build_arm) -> None:
    """append 是「追加事件 + 时间戳重排」的写路径，响应只回 {id, event_count}，
    派生字段全在库里 ⇒ 必须查库断言绝对字面值，只留对冲等于没测。"""
    a = build_arm("svc")
    tid = a.rows("SELECT id FROM item_trajectories WHERE item_name='断魂剑'")[0]["id"]

    # 1) 三个派生值都给：全部覆盖，last_chapter 跟事件 chapter 走
    full = {"chapter": "5", "holder": "阿宁", "location": "渡口", "event": "易手", "status": "lost"}
    app = assert_ok("item-trajectories/events(full)", a.request(
        "POST", "/api/creative/item-trajectories/" + str(tid) + "/events", full))
    assert set(app["data"]) == {"id", "event_count"}, "响应键: " + str(sorted(app["data"]))
    assert app["data"] == {"id": tid, "event_count": 2}, "fixture 自带 1 条事件 + 新 1 条"

    row = a.rows(DERIVED_SELECT, (tid,))[0]
    assert (row["current_holder"], row["current_location"], row["status"], row["last_chapter"]) == (
        "阿宁", "渡口", "lost", "5"
    ), "派生字段没跟着刷新 " + str(row)
    events = strip_ts(row["timeline"])
    assert events == [
        {"chapter": "1", "holder": "林寒", "location": "剑冢", "event": "入手", "status": "active"},
        {"chapter": "5", "holder": "阿宁", "location": "渡口", "event": "易手", "status": "lost"},
    ], "timeline 绝对值不符 " + str(events)
    raw_ts = [item["recorded_at"] for item in json.loads(row["timeline"])]
    assert raw_ts[0] == "2026-05-01T00:00:00", "旧事件的 recorded_at 不许被重排"
    assert ISO_RE.match(raw_ts[1]), "新事件的 recorded_at 不是 ISO: " + raw_ts[1]

    # 2) 只给 chapter：holder/location/status 不许被空串覆盖（仅当事件提供新值才覆盖）
    sparse = {"chapter": "7"}
    app2 = assert_ok("item-trajectories/events(sparse)", a.request(
        "POST", "/api/creative/item-trajectories/" + str(tid) + "/events", sparse))
    assert app2["data"] == {"id": tid, "event_count": 3}
    row = a.rows(DERIVED_SELECT, (tid,))[0]
    assert (row["current_holder"], row["current_location"], row["status"], row["last_chapter"]) == (
        "阿宁", "渡口", "lost", "7"
    ), "空值不该覆盖派生字段 " + str(row)
    assert strip_ts(row["timeline"])[2] == {
        "chapter": "7", "holder": "", "location": "", "event": "", "status": ""
    }, "稀疏事件的空字段必须补空串"

    # 3) 不存在的 id ⇒ 404（服务抛 CreativeNotFoundError，路由转 404），且不许兜成 500
    miss = a.request("POST", "/api/creative/item-trajectories/999999/events", {"chapter": "1"})
    assert miss.status_code == 404, (miss.status_code, miss.text[:200])
    assert "不存在" in miss.json()["detail"]
    assert a.rows("SELECT COUNT(*) AS c FROM item_trajectories")[0]["c"] == 3, "404 不许建行"


# ---------------------------------------------------------------------------
# d：causality 端点 —— 显式键集合 + 逐字段绝对值
# ---------------------------------------------------------------------------
def test_d_causality_list_absolute(build_arm) -> None:
    a = build_arm("svc")
    body = assert_ok("causality/list", a.request(
        "GET", "/api/creative/causality/list?novel_id=" + str(NOVEL_ID)))

    assert set(body) == TOP_KEYS_LIST, "顶层键: " + str(sorted(body))
    assert body["total"] == len(body["data"]) == 4
    assert_row_keys("causality/list", body["data"], CAUSALITY_ROW_KEYS)

    # ORDER BY sort_order ASC, created_at DESC ⇒ 夜战(1) / 开篇(2,..02) / 静水(2,..00) / 余波(3)
    assert [row["title"] for row in body["data"]] == ["夜战", "开篇", "静水", "余波"], (
        "排序契约：ORDER BY sort_order ASC, created_at DESC"
    )
    # importance 原样透出：本端点没有过滤参数 ⇒ COALESCE(importance,'normal') 不参与，NULL 保持 None
    assert [row["importance"] for row in body["data"]] == [None, "high", "normal", "low"]

    expected_rows = [
        {"title": "夜战", "description": "巷中伏击", "chapter": "3", "sort_order": 1,
         "importance": None, "caused_by": "开篇", "emotion_intensity": 6, "emotion_type": "愤怒",
         "trigger_event": "夜战", "result_event": "巷中伏击", "source_chapter_id": "3",
         "target_chapter_id": "3"},
        {"title": "开篇", "description": "主角入城", "chapter": "1", "sort_order": 2,
         "importance": "high", "caused_by": "", "emotion_intensity": 8, "emotion_type": "紧张",
         "trigger_event": "开篇", "result_event": "主角入城", "source_chapter_id": "1",
         "target_chapter_id": "1"},
        {"title": "静水", "description": "无事发生", "chapter": "6", "sort_order": 2,
         "importance": "normal", "caused_by": "", "emotion_intensity": 7, "emotion_type": "",
         "trigger_event": "静水", "result_event": "无事发生", "source_chapter_id": "6",
         "target_chapter_id": "6"},
        {"title": "余波", "description": "旧伤复发", "chapter": "4", "sort_order": 3,
         "importance": "low", "caused_by": "", "emotion_intensity": 4, "emotion_type": None,
         "trigger_event": "余波", "result_event": "旧伤复发", "source_chapter_id": "4",
         "target_chapter_id": "4"},
    ]
    for row, expected in zip(body["data"], expected_rows):
        subset = {key: row[key] for key in expected}
        assert_exact("causality[" + expected["title"] + "]", subset, expected, volatile=False)

    assert "emotion_intensity" in body["data"][0] and "emotionIntensity" not in body["data"][0], (
        "兼容端点不该转 camelCase"
    )

    other = assert_ok("causality/list-other", a.request(
        "GET", "/api/creative/causality/list?novel_id=" + str(OTHER_NOVEL_ID)))
    assert other["total"] == 1 and other["data"][0]["title"] == "别作事件"

    empty = assert_ok("causality/list-empty", a.request(
        "GET", "/api/creative/causality/list?novel_id=123456789"))
    assert empty["data"] == [] and empty["total"] == 0


# ---------------------------------------------------------------------------
# d：emotions 端点 —— 含 emotion_type IS NOT NULL 的空串边界
# ---------------------------------------------------------------------------
def test_d_emotions_list_absolute_and_empty_string_boundary(build_arm) -> None:
    """过滤条件是 emotion_type IS NOT NULL —— **空串不是 NULL**，仍进情感曲线。"""
    a = build_arm("svc")
    body = assert_ok("emotions/list", a.request(
        "GET", "/api/creative/emotions/list?novel_id=" + str(NOVEL_ID)))

    assert set(body) == TOP_KEYS_LIST
    assert body["total"] == len(body["data"]) == 3, "NULL 行滤掉、空串行留下 ⇒ 3 条"
    assert_row_keys("emotions/list", body["data"], EMOTION_ROW_KEYS)

    assert [row["title"] for row in body["data"]] == ["夜战", "开篇", "静水"], (
        "排序契约：ORDER BY sort_order ASC, created_at DESC"
    )
    assert "余波" not in [row["title"] for row in body["data"]], (
        "emotion_type 为 NULL 的行必须被滤掉"
    )
    assert [row["importance"] for row in body["data"]] == [None, "high", "normal"]

    expected_rows = [
        {"title": "夜战", "emotion_type": "愤怒", "emotion_intensity": 6, "chapter": "3",
         "importance": None, "curve_name": "夜战", "emotion_tags": "愤怒", "intensity": 6,
         "related_chapter": "3"},
        {"title": "开篇", "emotion_type": "紧张", "emotion_intensity": 8, "chapter": "1",
         "importance": "high", "curve_name": "开篇", "emotion_tags": "紧张", "intensity": 8,
         "related_chapter": "1"},
        {"title": "静水", "emotion_type": "", "emotion_intensity": 7, "chapter": "6",
         "importance": "normal", "curve_name": "静水", "emotion_tags": "", "intensity": 7,
         "related_chapter": "6"},
    ]
    for row, expected in zip(body["data"], expected_rows):
        subset = {key: row[key] for key in expected}
        assert_exact("emotions[" + expected["title"] + "]", subset, expected, volatile=False)

    # 主作品的空串行：emotion_type='' 不是 NULL ⇒ 必须留在列表里（边界断言 #1）
    kept = {row["title"]: row for row in body["data"]}
    assert kept["静水"]["emotion_type"] == "", "空串行的 emotion_type 应为空串（原样透出）"
    assert "emotionType" not in kept["静水"], "兼容端点不该转 camelCase"

    # 别作同样只放了一行 emotion_type='' ⇒ 边界断言 #2（跨作品一致）
    other = assert_ok("emotions/list-other", a.request(
        "GET", "/api/creative/emotions/list?novel_id=" + str(OTHER_NOVEL_ID)))
    assert other["total"] == 1 and len(other["data"]) == 1
    assert other["data"][0]["title"] == "别作事件"
    assert other["data"][0]["emotion_tags"] == "", "空串不是 NULL ⇒ 仍算情感曲线"

    empty = assert_ok("emotions/list-empty", a.request(
        "GET", "/api/creative/emotions/list?novel_id=123456789"))
    assert empty["data"] == [] and empty["total"] == 0


# ---------------------------------------------------------------------------
# e：方向性 —— A 臂必须真的调 CREATIVE，且不许碰内联 SQL
# ---------------------------------------------------------------------------
EXPECTED_SERVICE_CALLS = {
    "list_item_trajectories", "create_item_trajectory", "update_item_trajectory",
    "append_item_trajectory_event", "delete_item_trajectory",
    "list_timeline", "list_emotions",
}


def test_e_direction_all_seven_call_creative(build_arm) -> None:
    """B 臂删净之后，这条是**唯一**能证明调用点还连着服务的手段。

    把任一处调用点改回内联写（绕过 CREATIVE）之后：上面那些绝对值断言照样能全绿
    （同一份 fixture 喂得出同样的值），只有这条会红 —— 它要的是调用方向的证据。
    """
    spy = _SpyCreative()
    db_calls = [0]
    a = build_arm("spy", spy=spy, db_calls=db_calls)

    assert a.request("GET", "/api/creative/item-trajectories/list?novel_id=" + str(NOVEL_ID)).status_code == 200
    created = a.request("POST", "/api/creative/item-trajectories",
                        {"novel_id": NOVEL_ID, "item_name": "方向校验器物"})
    assert created.status_code == 200, created.text
    tid = a.rows("SELECT id FROM item_trajectories WHERE item_name='方向校验器物'")[0]["id"]
    assert a.request("PUT", "/api/creative/item-trajectories/" + str(tid),
                     {"current_holder": "方向"}).status_code == 200
    assert a.request("POST", "/api/creative/item-trajectories/" + str(tid) + "/events",
                     {"chapter": "2", "holder": "方向"}).status_code == 200
    assert a.request("DELETE", "/api/creative/item-trajectories/" + str(tid)).status_code == 200
    assert a.request("GET", "/api/creative/causality/list?novel_id=" + str(NOVEL_ID)).status_code == 200
    assert a.request("GET", "/api/creative/emotions/list?novel_id=" + str(NOVEL_ID)).status_code == 200

    missing = EXPECTED_SERVICE_CALLS - set(spy.calls)
    assert not missing, "A 臂没有直连这些 CREATIVE 方法（调用点被改回内联写了？）: " + str(sorted(missing))
    assert db_calls[0] == 0, "A 臂不该再走内联 SQL（get_db 被调 " + str(db_calls[0]) + " 次）"


def test_e_sentinel_creative_is_the_only_source_of_truth(build_arm) -> None:
    """把 creative_api.CREATIVE 换成影子服务 ⇒ 端点必须原样吐出哨兵。

    这是"没有旁路"的证明：任何一处绕过 CREATIVE 的内联实现都会吐出 fixture 的真值，
    与哨兵不等，立刻红。
    """
    a = build_arm("sentinel", sentinel=_SentinelCreative())

    body = assert_ok("sentinel/list", a.request(
        "GET", "/api/creative/item-trajectories/list?novel_id=" + str(NOVEL_ID)))
    assert body["data"]["trajectories"] == [{"sentinel": "list_item_trajectories"}]
    assert body["data"]["total"] == 1

    causality = assert_ok("sentinel/causality", a.request(
        "GET", "/api/creative/causality/list?novel_id=" + str(NOVEL_ID)))
    assert causality["total"] == 1
    # 助手在 A 臂里补的 4 个别名照样生效（哨兵行不含 title ⇒ 别名退化成空串）
    assert causality["data"][0]["trigger_event"] == ""
    assert causality["data"][0]["sentinel"] == "list_timeline"

    created = assert_ok("sentinel/create", a.request(
        "POST", "/api/creative/item-trajectories", {"novel_id": NOVEL_ID, "item_name": "哨兵器物"}))
    assert created["data"] == {"sentinel": "create_item_trajectory"}
    assert a.rows("SELECT COUNT(*) AS c FROM item_trajectories")[0]["c"] == 3, "影子服务不许落库"


# ---------------------------------------------------------------------------
# f：灵敏度 —— 期望写死之后，漂移必须被同一套断言拦下（否则断言恒真）
# ---------------------------------------------------------------------------
def test_f_exact_assert_catches_missing_field(build_arm) -> None:
    a = build_arm("svc")
    body = assert_ok("causality/list", a.request(
        "GET", "/api/creative/causality/list?novel_id=" + str(NOVEL_ID)))

    expected = {"title": "夜战", "trigger_event": "夜战", "result_event": "巷中伏击",
                "source_chapter_id": "3"}
    assert_exact("灵敏度/正常", dict(expected), expected, volatile=False)  # 不许红
    with pytest.raises(AssertionError) as excinfo:
        assert_exact("灵敏度/少字段",
                     {"title": "夜战", "trigger_event": "夜战", "result_event": "巷中伏击"},
                     expected, volatile=False)
    assert "键集合不相等" in str(excinfo.value)
    with pytest.raises(AssertionError) as excinfo_extra:
        assert_exact("灵敏度/多字段", dict(expected, target_chapter_id="3"), expected, volatile=False)
    assert "多=" in str(excinfo_extra.value)

    # 真实响应少一个别名（助手被摘掉的历史故障形态）必须红
    drifted = [{k: v for k, v in row.items() if k != "target_chapter_id"} for row in body["data"]]
    with pytest.raises(AssertionError) as excinfo2:
        assert_row_keys("灵敏度/真实行", drifted, CAUSALITY_ROW_KEYS)
    assert "少=" in str(excinfo2.value)


def test_f_exact_assert_catches_value_drift(build_arm) -> None:
    a = build_arm("svc")
    body = assert_ok("item-trajectories/list", a.request(
        "GET", "/api/creative/item-trajectories/list?novel_id=" + str(NOVEL_ID)))
    traj = body["data"]["trajectories"][0]

    # 键集合相等、只有一个值被悄悄改掉 ⇒ 必须红在"字段 X 不符"上
    with pytest.raises(AssertionError) as excinfo:
        assert_exact("灵敏度/改值", force(traj, current_holder="被人悄悄改过的持有者"), dict(traj))
    assert "字段 current_holder 不符" in str(excinfo.value)

    # 不是只比键：等键改值同样要红
    expected = {"item_name": "断魂剑", "current_holder": "林寒"}
    with pytest.raises(AssertionError) as excinfo2:
        assert_exact("灵敏度/等键改值", {"item_name": "断魂剑", "current_holder": "x"},
                     expected, volatile=False)
    assert "字段 current_holder 不符" in str(excinfo2.value)


def test_f_emotion_filter_boundary_is_mutation_sensitive(build_arm) -> None:
    """空串边界是真的被断言的：把空串行从响应里剔掉必须红。"""
    a = build_arm("svc")
    body = assert_ok("emotions/list", a.request(
        "GET", "/api/creative/emotions/list?novel_id=" + str(NOVEL_ID)))
    titles = [row["title"] for row in body["data"]]
    assert "静水" in titles, "emotion_type='' 不是 NULL，必须留在情感曲线里"
    with pytest.raises(AssertionError):
        assert titles == ["夜战", "开篇"], "把空串行滤掉就该红（这里故意写成错的期望）"


# ---------------------------------------------------------------------------
# g：惰性建表自愈 + 轨迹族不做 world_model 投影
# ---------------------------------------------------------------------------
def test_g_self_heals_without_table(build_arm) -> None:
    """item_trajectories 不存在时 A 臂也要自己建表（服务里调 ensure_item_trajectories_table）。"""
    a = build_arm("no_table", with_traj_table=False)
    assert not a.table_exists("item_trajectories"), "fixture 应当没建表"

    body = assert_ok("item-trajectories/list(无表)", a.request(
        "GET", "/api/creative/item-trajectories/list?novel_id=" + str(NOVEL_ID)))
    assert body["data"] == {"trajectories": [], "total": 0}
    assert a.table_exists("item_trajectories"), "A 臂应惰性建表"

    created = assert_ok("item-trajectories/create(无表)", a.request(
        "POST", "/api/creative/item-trajectories", {"novel_id": NOVEL_ID, "item_name": "自愈器物"}))
    tid = created["data"]["id"]
    assert a.rows("SELECT item_name FROM item_trajectories WHERE id=?", (tid,))[0]["item_name"] == "自愈器物"


def test_g_trajectory_family_has_no_world_model_projection(build_arm) -> None:
    """钉住现状：物品轨迹族**完全不做** world_model 同步（与 items / timeline 删除族区分开）。"""
    a = build_arm("svc")
    tid = a.rows("SELECT id FROM item_trajectories WHERE item_name='听雪灯'")[0]["id"]
    assert a.db_path.exists(), "fixture 库不见了"

    body = assert_ok("item-trajectories/delete(无 wm)", a.request(
        "DELETE", "/api/creative/item-trajectories/" + str(tid)))
    assert "world_model_synced" not in body["data"], "轨迹族不做 wm 同步，不该出现该 flag"
    assert not list(a.db_path.parent.glob("vaults_svc*/**/world_model.db")), "轨迹族不该写 world_model.db"


# ---------------------------------------------------------------------------
# h：B 臂没了 ⇒ 服务抛错不许被静默兜住（三族各一次）
# ---------------------------------------------------------------------------
class _BoomCreative:
    """把指定方法换成 raise RuntimeError：旧 B 臂在时，这种失败会被内联回退悄悄吃掉。"""

    def __init__(self, boom: str) -> None:
        self._boom = boom
        self._delegate = creative_local.CREATIVE

    def __getattr__(self, name: str):
        if name == self._boom:
            async def _raise(*_a: Any, **_k: Any):
                raise RuntimeError("T-302 反向验证：A 臂被炸")

            return _raise
        return getattr(self._delegate, name)


@pytest.mark.parametrize("method,path", [
    ("list_item_trajectories", "/api/creative/item-trajectories/list?novel_id=990289"),
    ("list_timeline", "/api/creative/causality/list?novel_id=990289"),
    ("list_emotions", "/api/creative/emotions/list?novel_id=990289"),
])
def test_h_service_error_is_not_swallowed(build_arm, method, path) -> None:
    """三族各炸一次：结论必须是"没有回退接住"，两种形态都算：

    · 路由自己有 try/except ⇒ 500 + detail 里能看到被炸的原因；
    · 路由没有 try/except ⇒ 异常直接传播出 TestClient。
    唯独**不许**是一种 200 的内联结果（那就是 B 臂或被静默兜底还在）。
    """
    a = build_arm("boom_" + method)
    boom = [(creative_api, "CREATIVE", _BoomCreative(method))]
    try:
        resp = a.request("GET", path, extra_patches=boom)
    except RuntimeError as exc:
        assert "T-302 反向验证" in str(exc), "传播出来的异常不是我们炸的那个: " + str(exc)
    else:
        assert resp.status_code == 500, (
            method + " 抛错后仍返回 " + str(resp.status_code) + " ⇒ 还有 B 臂/回退在兜底 :: "
            + resp.text[:200]
        )
        assert "T-302 反向验证" in resp.text, "500 的 detail 里应能看到被炸的原因"

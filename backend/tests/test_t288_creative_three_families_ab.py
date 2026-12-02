"""T-288（B5 切片 3）/ T-300 S3 收尾：creative 域 timeline / items / linkages 三族的直连契约冻结。

历史（口径变更的原因）
----------------------
T-288（B5 切片 3）把这三族 9 处调用点从 ```_svc = _creative_svc(); if _svc is not None: ... else 内联 SQL```
改成直连 ```app.services.creative_local.CREATIVE```，内联 SQL 留在 ```_CREATIVE_LEGACY_SQL_AB``` 开关
后面当 B 臂，用「同一 fixture 打两臂 + 逐字段对冲」验等。

T-300 S3 把这 9 处 B 臂整段删净（**304 行内联实现 + 9 行开关外壳 = 313 行**，开关 38 → 29），
两臂只剩一臂，对冲这种证法本身失效。因此本文件的断言口径从「A == B」换成 **A-only 契约冻结**：

1. 键集合：从「两臂相等」改成**显式期望**——TOP_KEYS_* / TIMELINE_KEYS / ITEMS_KEYS /
   ITEM_WRITE_KEYS / LINKAGE_KEYS / TIMELINE_WRITE_KEYS 把键名逐字列出来；
2. 逐字段：从「A 逐字段 == B 逐字段」改成**对 fixture 的绝对值**——TIMELINE_ROWS_EXPECTED
   等常量把 id 与 created_at/updated_at 一起钉死（读路径不做任何易变键规范化）；
3. 落库 SELECT、world_model.db 三方投影、world_model_synced 的**现状语义**、灵敏度用例逐条保留；
4. 方向断言**加强**：```_CREATIVE_LEGACY_SQL_AB``` 恒定置 **True**（legacy 模式）时，三族仍必须走
   CREATIVE 且 ```get_db()``` 0 次 —— 旧版只能证明「True 时走内联」，现在这条正面证明「B 臂真的没了」。

本切片独有的三件事（保留）
--------------------------
1. **方向性断言**（T-287 §27.9 记的方法论坑）：只做字段断言时，"把调用点改回内联写"照样能绿
   （自己和自己比当然相等）。所以另有 CREATIVE 记账代理 + get_db 计数：A 臂必须调到
   CREATIVE.xxx 且 get_db 0 次。
2. **items 写路径的 world_model 三方一致性**：create / update / delete 之后，app.db 主表、
   world_model.db 的 entities_index 与 legacy_id_map 三处投影逐个断言（包含"其实不同步"
   这一既有事实的钉住，见 test_c_items_write_contract_and_landing）。
3. **world_model_synced 的现状语义**：它只表示"连接能开 + commit 成功"，不代表真删到行。
   本批不改语义，只钉住（test_c_world_model_synced_means_conn_and_commit_only）。

门（与任务书对齐）
------------------
a 9 处收敛（开关 38 → 29，函数体内再无 _CREATIVE_LEGACY_SQL_AB）；b timeline 读/写契约；
c items 读/写契约 + linkages；d items 写族落库与 world_model 投影三方一致；
e world_model_synced 现状语义钉住；f 方向性断言（必须调 CREATIVE / get_db 0 次）；
g 灵敏度（少字段 / 改值 / 少顶层键 / 少一行必红）。
"""
from __future__ import annotations

import ast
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


NOVEL_ID = 990288
OTHER_NOVEL_ID = 770288
#: 有 app.db 行、但**没有** world_model.db 文件的作品（provider 不给连接 ⇒ flag False）
NO_WM_NOVEL_ID = 660288

#: 易变字段：id / 时间戳（含 camelCase 形态）
VOLATILE_KEYS = frozenset({"id", "created_at", "updated_at", "createdAt", "updatedAt"})

APP_SCHEMA = """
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
CREATE TABLE items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT NOT NULL,
    name TEXT NOT NULL,
    icon TEXT DEFAULT '',
    category TEXT DEFAULT '装备',
    sub_category TEXT DEFAULT '',
    rarity TEXT DEFAULT '普通',
    effect TEXT DEFAULT '',
    acquisition TEXT DEFAULT '',
    status TEXT DEFAULT '未获取',
    owner_id TEXT DEFAULT '',
    location_id TEXT DEFAULT '',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE creative_linkages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT NOT NULL,
    chapter_id INTEGER NOT NULL,
    element_type TEXT NOT NULL,
    element_id TEXT NOT NULL,
    paragraph_num INTEGER DEFAULT 0,
    snippet TEXT DEFAULT '',
    associated_event TEXT DEFAULT '',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
"""

#: entities_index / legacy_id_map 是真实 schema 就有的；events 是**删除族代码里写的表名**
#: （creative_service.py::_DELETE_TARGETS["timeline_event"] -> wm_entity_table="events"），
#: 而 app/world_model/schema.py:126 的真实表叫 events_index。两者不一致这件事由
#: test_b_timeline_delete_without_events_table_is_not_synced 钉住。
WM_SCHEMA_BASE = """
CREATE TABLE entities_index (
    id TEXT PRIMARY KEY,
    novel_id TEXT,
    name TEXT,
    entity_type TEXT,
    aliases TEXT DEFAULT '[]',
    branch_id TEXT DEFAULT 'main',
    importance INTEGER DEFAULT 50,
    status TEXT DEFAULT 'active',
    parsed_at TEXT
);
CREATE TABLE legacy_id_map (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT,
    old_id TEXT,
    old_table TEXT,
    new_id TEXT,
    new_table TEXT
);
"""
WM_SCHEMA_EVENTS = """
CREATE TABLE events (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    branch_id TEXT NOT NULL DEFAULT 'main'
);
"""

#: (title, description, time_label, chapter, event_type, sort_order, importance,
#:  caused_by, emotion_intensity, emotion_type, created_at)
TIMELINE_ROWS = [
    ("开篇", "主角入城", "清晨", "1", "plot", 2, "high", "", 8, "紧张", "2026-04-01T00:00:02"),
    ("夜战", "巷中伏击", "深夜", "3", "battle", 1, "medium", "开篇", 6, "愤怒", "2026-04-01T00:00:03"),
    ("余波", "旧伤复发", "翌日", "4", "plot", 3, None, "", 4, "低落", "2026-04-01T00:00:01"),
]

#: (name, icon, category, sub_category, rarity, effect, acquisition, status,
#:  owner_id, location_id, created_at)；第 3 行刻意给 NULL，走 or-默认分支
ITEMS_ROWS = [
    ("断魂剑", "sword", "武器", "剑", "传说", "斩魂", "古墓", "已获取", "char_1", "loc_1",
     "2026-04-02T00:00:02"),
    ("听雪灯", "", "杂物", "", "普通", "", "", "未获取", "", "", "2026-04-02T00:00:03"),
    ("残卷", "", None, "", None, "", "", None, "", "", "2026-04-02T00:00:01"),
]

#: (chapter_id, element_type, element_id, paragraph_num, snippet, associated_event, created_at)
LINKAGE_ROWS = [
    (1, "character", "char_1", 3, "他抬头看天", "开篇", "2026-04-02T00:00:01"),
    (2, "item", "item_1", 7, "剑鸣不止", "夜战", "2026-04-02T00:00:02"),
]

#: world_model.db 预置：一个道具实体 + 一个事件行 + 三条 legacy 映射（含别族干扰行）
WM_ENTITY_ROWS = [
    ("char_fixture288", "character", "林寒"),
    ("item_fixture288", "item", "断魂剑"),
]
WM_LEGACY_ROWS = [
    ("1", "items", "item_fixture288"),
    ("1", "timeline_events", "evt_fixture288"),
    ("1", "characters", "char_fixture288"),
]
WM_EVENT_ROWS = [("evt_fixture288", "开篇")]


# ---------------------------------------------------------------------------
# fixture 构建
# ---------------------------------------------------------------------------
def _build_app_db(db_path: Path) -> None:
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(APP_SCHEMA)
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
             "2026-04-01T00:00:09", "2026-04-01T00:00:09"),
        )
        for row in ITEMS_ROWS:
            conn.execute(
                "INSERT INTO items (novel_id, name, icon, category, sub_category, rarity, effect, "
                "acquisition, status, owner_id, location_id, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (str(NOVEL_ID), *row) + (row[-1],),
            )
        conn.execute(
            "INSERT INTO items (novel_id, name, icon, category, sub_category, rarity, effect, "
            "acquisition, status, owner_id, location_id, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (str(OTHER_NOVEL_ID), "别作道具", "", "杂物", "", "普通", "", "", "未获取", "", "",
             "2026-04-02T00:00:09", "2026-04-02T00:00:09"),
        )
        # 有行、无 world_model.db 的作品：删除时 provider 不给连接
        conn.execute(
            "INSERT INTO items (novel_id, name, icon, category, sub_category, rarity, effect, "
            "acquisition, status, owner_id, location_id, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (str(NO_WM_NOVEL_ID), "无库道具", "", "杂物", "", "普通", "", "", "未获取", "", "",
             "2026-04-02T00:00:10", "2026-04-02T00:00:10"),
        )
        for row in LINKAGE_ROWS:
            conn.execute(
                "INSERT INTO creative_linkages (novel_id, chapter_id, element_type, element_id, "
                "paragraph_num, snippet, associated_event, created_at) VALUES (?,?,?,?,?,?,?,?)",
                (str(NOVEL_ID), *row),
            )
        conn.execute(
            "INSERT INTO creative_linkages (novel_id, chapter_id, element_type, element_id, "
            "paragraph_num, snippet, associated_event, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (str(OTHER_NOVEL_ID), 1, "character", "char_9", 1, "别作", "", "2026-04-02T00:00:09"),
        )
        conn.commit()
    finally:
        conn.close()


def _build_world_model(vaults_dir: Path, *, with_events: bool = True) -> None:
    vault = vaults_dir / str(NOVEL_ID)
    vault.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(vault / "world_model.db")
    try:
        conn.executescript(WM_SCHEMA_BASE)
        if with_events:
            conn.executescript(WM_SCHEMA_EVENTS)
            for evt_id, name in WM_EVENT_ROWS:
                conn.execute(
                    "INSERT INTO events (id, name, branch_id) VALUES (?,?,'main')", (evt_id, name)
                )
        for wm_id, entity_type, name in WM_ENTITY_ROWS:
            conn.execute(
                "INSERT INTO entities_index (id, novel_id, name, entity_type, aliases, branch_id, "
                "importance, status, parsed_at) VALUES (?,?,?,?,'[]','main',50,'active',"
                "'2026-04-01T00:00:00')",
                (wm_id, str(NOVEL_ID), name, entity_type),
            )
        for old_id, old_table, new_id in WM_LEGACY_ROWS:
            conn.execute(
                "INSERT INTO legacy_id_map (novel_id, old_id, old_table, new_id, new_table) "
                "VALUES (?,?,?,?,'entities_index')",
                (str(NOVEL_ID), old_id, old_table, new_id),
            )
        conn.commit()
    finally:
        conn.close()


class _DecoyCreative:
    """影子服务：任何调用都记下来并返回哨兵——它一旦被当真源，结果必然不等于 B 臂。"""

    def __init__(self) -> None:
        self.calls: List[str] = []

    def __getattr__(self, name: str):
        async def _boom(*_args: Any, **_kwargs: Any):
            self.calls.append(name)
            return {"decoy": True, "method": name}

        return _boom


class _SpyCreative:
    """CREATIVE 的记账代理：转发真身，同时记下被调到的服务方法名与当时的 A/B 开关值。

    这是「反向验证」的抓手——只做字段断言是**看不出**调用点被改回内联写的：
    调用点和断言同源时结果当然对（断言反而全绿）。T-300 S3 起顺手记 flags：
    三族 B 臂已删净，开关置 True 也必须仍然调到这里。
    """

    def __init__(self, delegate: Any = None) -> None:
        self._delegate = delegate if delegate is not None else creative_local.CREATIVE
        self.calls: List[str] = []
        self.flags: List[Any] = []

    def __getattr__(self, name: str):
        attr = getattr(self._delegate, name)
        if not callable(attr):
            return attr

        def _call(*args: Any, **kwargs: Any):
            self.calls.append(name)
            # S8（T-311）：开关对象已删除 ⇒ 记账的是「调用时它是否还挂着」，恒为 False。
            self.flags.append(hasattr(creative_api, "_CREATIVE_LEGACY_SQL_AB"))
            return attr(*args, **kwargs)

        return _call


class _Arm:
    """一臂：独立 fixture 库 + 独立 TestClient + 自己的一整套 patch。"""

    def __init__(self, name, client, db_path, vaults_dir, patches, mp) -> None:
        self.name = name
        self.client = client
        self.db_path = db_path
        self.vaults_dir = vaults_dir
        self._patches = patches
        self._mp = mp

    def request(self, method: str, path: str, json_body: Optional[dict] = None):
        with self._mp.context() as scoped:
            for target, attr, value in self._patches:
                scoped.setattr(target, attr, value)
            return self.client.request(method, path, json=json_body)

    def rows(self, sql: str, params: tuple = ()) -> List[dict]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]
        finally:
            conn.close()

    def wm_rows(self, sql: str, params: tuple = (), novel_id: Any = None) -> List[dict]:
        target = NOVEL_ID if novel_id is None else novel_id
        conn = sqlite3.connect(self.vaults_dir / str(target) / "world_model.db")
        conn.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]
        finally:
            conn.close()


@pytest.fixture
def build_arm(tmp_path, monkeypatch):
    """建一套独立 fixture 的 arm。

    S8（T-311）把开关对象本身删掉了：连「置 True 走 legacy」这个形态都不再存在，
    比 S3 的「恒定置 True 也直连」更硬 —— 记账代理记下的是「调用它时开关是否还挂着」，
    恒为 False 就是「开关与被删的分支一起消失」的正向证据。
    """
    counters: Dict[str, int] = {}

    def _build(
        arm: str,
        *,
        decoy: Optional[_DecoyCreative] = None,
        spy: Optional[_SpyCreative] = None,
        db_calls: Optional[List[int]] = None,
        with_events: bool = True,
    ) -> _Arm:
        counters[arm] = counters.get(arm, 0) + 1
        suffix = arm + str(counters[arm])
        db_path = tmp_path / ("app_" + suffix + ".db")
        _build_app_db(db_path)
        vaults_dir = tmp_path / ("vaults_" + suffix)
        vaults_dir.mkdir()
        _build_world_model(vaults_dir, with_events=with_events)

        # S8（T-311）：A/B 开关已删除 ⇒ 这里不再有「置 True」这条 patch。
        assert not hasattr(creative_api, "_CREATIVE_LEGACY_SQL_AB"), "S8 已删的 A/B 开关又回来了"
        assert not hasattr(creative_api, "_creative_svc"), "S8 已删的本地解析点又回来了"
        patches: List[tuple] = [
            (paths, "DATABASE_PATH", db_path),
            (paths, "VAULTS_DIR", vaults_dir),
        ]
        if spy is not None:
            patches.append((creative_api, "CREATIVE", spy))
        if db_calls is not None:
            real_get_db = creative_api.get_db

            async def _counting_get_db(_real=real_get_db):
                db_calls[0] += 1
                return await _real()

            patches.append((creative_api, "get_db", _counting_get_db))
        if decoy is not None:
            # S8（T-311）：本地解析点已删除，影子只能从 CREATIVE 本身注入（见 e 段用例）。
            patches.append((creative_api, "CREATIVE", decoy))

        app = FastAPI()
        app.include_router(creative_api.router, prefix="/api")
        return _Arm(arm, TestClient(app), db_path, vaults_dir, patches, monkeypatch)

    return _build


# ---------------------------------------------------------------------------
# 契约断言（T-300 S3：A/B 对冲 → A-only 显式期望）
# ---------------------------------------------------------------------------
class _Volatile:
    """易变字段（id / 时间戳）的占位：只要求存在且非 None，其余字段一律要求绝对值。"""

    def __repr__(self) -> str:
        return "<volatile>"


VOLATILE = _Volatile()


class _StubResponse:
    """把 dict 包成"像 resp"的东西，供灵敏度用例证明断言不是空转。"""

    def __init__(self, body: dict, status_code: int = 200) -> None:
        self._body = dict(body)
        self.status_code = status_code
        self.text = repr(self._body)

    def json(self) -> dict:
        return self._body


def _rows_keys(rows: Any) -> List[str]:
    if not isinstance(rows, list):
        return []
    return sorted({k for row in rows if isinstance(row, dict) for k in row})


def assert_envelope(
    tag: str,
    resp,
    *,
    top_keys: List[str],
    row_keys: Optional[List[str]] = None,
    count: Optional[int] = None,
    total: Optional[int] = None,
) -> dict:
    """状态码 200 + 顶层键集合（显式）+ code/message 绝对值 + data 项键集合 + 条数。"""
    assert resp.status_code == 200, (
        tag + ": 期望 200，实际 " + str(resp.status_code) + " :: " + resp.text[:400]
    )
    body = resp.json()
    assert set(body) == set(top_keys), (
        tag + ": 顶层键集合不符 期望=" + str(sorted(top_keys)) + " 实际=" + str(sorted(body))
    )
    assert body["code"] == 0, tag + ": code 必须是 0，实际 " + repr(body.get("code"))
    assert body["message"] == "success", tag + ": message 必须是 success，实际 " + repr(body.get("message"))
    # 空结果集没有"项键集合"可言：只由 count 断言条数，键集合交给非空分支
    if row_keys is not None and body.get("data"):
        got = _rows_keys(body.get("data"))
        assert got == sorted(row_keys), (
            tag + ": data 项键集合不符 期望=" + str(sorted(row_keys)) + " 实际=" + str(got)
        )
    if count is not None:
        assert isinstance(body.get("data"), list), tag + ": data 不是列表: " + repr(body.get("data"))
        assert len(body["data"]) == count, (
            tag + ": 条数 " + str(len(body["data"])) + " 期望 " + str(count)
        )
    if total is not None:
        assert body.get("total") == total, (
            tag + ": total=" + repr(body.get("total")) + " 期望 " + repr(total)
        )
    return body


def assert_rows_equal(tag: str, body: dict, expected: List[dict]) -> None:
    """逐字段绝对值：连 id 与时间戳一起钉（fixture 全是确定值，这里不做任何规范化）。"""
    assert isinstance(body.get("data"), list), tag + ": data 不是列表: " + repr(body.get("data"))
    assert body["data"] == expected, (
        tag + ": 逐字段不等于 fixture 绝对值 / 实际=" + repr(body["data"]) + " / 期望=" + repr(expected)
    )


def assert_write_data(tag: str, body: dict, *, keys: List[str], values: Dict[str, Any]) -> dict:
    """写路径的 data：精确键集合 + 显式字段值（易变键传 VOLATILE）。"""
    data = body.get("data")
    assert isinstance(data, dict), tag + ": data 不是 dict: " + repr(data)
    assert set(data) == set(keys), (
        tag + ": data 键集合不符 期望=" + str(sorted(keys)) + " 实际=" + str(sorted(data))
    )
    for key in keys:
        if key not in values:
            continue
        want = values[key]
        if want is VOLATILE:
            assert data[key] is not None, tag + ": 易变字段 " + key + " 不该是 None"
            continue
        assert data[key] == want, tag + ": " + key + "=" + repr(data[key]) + " 期望 " + repr(want)
    return data


# ---------------------------------------------------------------------------
# 显式期望（一）：键集合逐字列出
# ---------------------------------------------------------------------------
TOP_KEYS_SIMPLE = ["code", "message", "data"]
TOP_KEYS_TOTAL = ["code", "message", "data", "total"]

TIMELINE_KEYS = [
    "id", "novelId", "title", "description", "timeLabel", "chapter", "eventType", "sortOrder",
    "importance", "createdAt", "updatedAt", "causedBy", "emotionIntensity", "emotionType",
]
TIMELINE_WRITE_KEYS = [
    "id", "novel_id", "title", "description", "time_label", "chapter", "event_type", "caused_by",
    "emotion_intensity", "emotion_type", "importance", "sort_order", "created_at", "updated_at",
]
ITEMS_KEYS = [
    "id", "name", "icon", "category", "subCategory", "rarity", "effect", "acquisition", "status",
    "ownerId", "locationId", "createdAt", "updatedAt",
]
ITEM_WRITE_KEYS = [
    "id", "novelId", "name", "icon", "category", "subCategory", "rarity", "effect", "acquisition",
    "status", "ownerId", "locationId", "createdAt", "updatedAt",
]
LINKAGE_KEYS = [
    "id", "novel_id", "chapter_id", "element_type", "element_id", "paragraph_num", "snippet",
    "associated_event", "created_at",
]


# ---------------------------------------------------------------------------
# 显式期望（二）：fixture 绝对值（读路径；排序契约体现在列表顺序里）
# ---------------------------------------------------------------------------
#: ORDER BY sort_order ASC, created_at DESC ⇒ 夜战(1) / 开篇(2) / 余波(3)
TIMELINE_ROWS_EXPECTED: List[dict] = [
    {
        "id": 2, "novelId": str(NOVEL_ID), "title": "夜战", "description": "巷中伏击",
        "timeLabel": "深夜", "chapter": "3", "eventType": "battle", "sortOrder": 1,
        "importance": "medium", "createdAt": "2026-04-01T00:00:03",
        "updatedAt": "2026-04-01T00:00:03", "causedBy": "开篇", "emotionIntensity": 6,
        "emotionType": "愤怒",
    },
    {
        "id": 1, "novelId": str(NOVEL_ID), "title": "开篇", "description": "主角入城",
        "timeLabel": "清晨", "chapter": "1", "eventType": "plot", "sortOrder": 2,
        "importance": "high", "createdAt": "2026-04-01T00:00:02",
        "updatedAt": "2026-04-01T00:00:02", "causedBy": "", "emotionIntensity": 8,
        "emotionType": "紧张",
    },
    {
        "id": 3, "novelId": str(NOVEL_ID), "title": "余波", "description": "旧伤复发",
        "timeLabel": "翌日", "chapter": "4", "eventType": "plot", "sortOrder": 3,
        "importance": None, "createdAt": "2026-04-01T00:00:01",
        "updatedAt": "2026-04-01T00:00:01", "causedBy": "", "emotionIntensity": 4,
        "emotionType": "低落",
    },
]

#: ORDER BY id ASC；第 3 行 fixture 给 NULL ⇒ or-默认分支必须变成 装备/普通/未获取
ITEMS_ROWS_EXPECTED: List[dict] = [
    {
        "id": 1, "name": "断魂剑", "icon": "sword", "category": "武器", "subCategory": "剑",
        "rarity": "传说", "effect": "斩魂", "acquisition": "古墓", "status": "已获取",
        "ownerId": "char_1", "locationId": "loc_1",
        "createdAt": "2026-04-02T00:00:02", "updatedAt": "2026-04-02T00:00:02",
    },
    {
        "id": 2, "name": "听雪灯", "icon": "", "category": "杂物", "subCategory": "",
        "rarity": "普通", "effect": "", "acquisition": "", "status": "未获取",
        "ownerId": "", "locationId": "",
        "createdAt": "2026-04-02T00:00:03", "updatedAt": "2026-04-02T00:00:03",
    },
    {
        "id": 3, "name": "残卷", "icon": "", "category": "装备", "subCategory": "",
        "rarity": "普通", "effect": "", "acquisition": "", "status": "未获取",
        "ownerId": "", "locationId": "",
        "createdAt": "2026-04-02T00:00:01", "updatedAt": "2026-04-02T00:00:01",
    },
]

#: ORDER BY created_at DESC ⇒ item(2) / character(1)；本族**不做** camelCase 转换（键名保持 snake_case）
LINKAGES_ROWS_EXPECTED: List[dict] = [
    {
        "id": 2, "novel_id": str(NOVEL_ID), "chapter_id": 2, "element_type": "item",
        "element_id": "item_1", "paragraph_num": 7, "snippet": "剑鸣不止",
        "associated_event": "夜战", "created_at": "2026-04-02T00:00:02",
    },
    {
        "id": 1, "novel_id": str(NOVEL_ID), "chapter_id": 1, "element_type": "character",
        "element_id": "char_1", "paragraph_num": 3, "snippet": "他抬头看天",
        "associated_event": "开篇", "created_at": "2026-04-02T00:00:01",
    },
]


# ---------------------------------------------------------------------------
# a：调用点收敛（开关 66 → 38 → 29；三族 9 处 B 臂归零）
# ---------------------------------------------------------------------------
THREE_FAMILY_FUNCS = frozenset({
    "get_timeline_list", "create_timeline_event", "update_timeline_event", "delete_timeline_event",
    "list_items_isolated", "create_item", "update_item", "delete_item",
    "list_linkages_isolated",
})

#: T-298 S1 删三族 13 处 ⇒ 53；S2 再删两族 15 处 ⇒ 38；T-300 S3 再删本三族 9 处 ⇒ 29；
#: T-302 S4 再删 item-trajectories/causality/emotions 7 处 ⇒ 22。
#: T-305 S5 删净 voice 四处 + story 三处共 7 处（22 − 7 ⇒ 15）。
#: T-306 S6 删净 arc-check 六处 + pipeline 两处共 8 处（15 − 8 ⇒ 7）。
#: T-309 S7 删净最后 7 处（revision 4 + proseforge/anomalies 3）⇒ 开关归零 0。
REMAINING_LEGACY_SWITCHES_MIN = 0


def test_a_call_sites_collapsed_to_direct_connect() -> None:
    src = Path(creative_api.__file__).read_text(encoding="utf-8")

    # 单调守卫（与 test_t283/t287 同款）：方向断言——getter 只许降、直连点只许增。
    assert src.count("_creative_svc") == 0, (
        "S8 之后连 getter 的 def 都不许留（实为 " + str(src.count("_creative_svc")) + "）"
    )
    assert src.count("CREATIVE.") >= 66, (
        "直连点只许增不许减（T-295 收口时是 66，实为 " + str(src.count("CREATIVE.")) + "）"
    )
    assert src.count("if not _CREATIVE_LEGACY_SQL_AB:") >= REMAINING_LEGACY_SWITCHES_MIN, (
        "B 臂开关只许降不许升（T-309 S7 删净最后 7 处、开关归零后是 "
        + str(REMAINING_LEGACY_SWITCHES_MIN)
        + "，实为 "
        + str(src.count("if not _CREATIVE_LEGACY_SQL_AB:"))
        + "）"
    )
    assert src.count("if _svc is not None") == 0, (
        "getter 分支必须归零（T-295 收口，实为 " + str(src.count("if _svc is not None")) + "）"
    )
    assert not hasattr(creative_api, "_creative_svc"), "S8 已删的本地解析点又回来了"

    tree = ast.parse(src)
    seen: Dict[str, int] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef) and node.name in THREE_FAMILY_FUNCS:
            body = ast.get_source_segment(src, node) or ""
            seen[node.name] = body.count("_svc")
            assert "CREATIVE." in body, node.name + " 没有直连 CREATIVE"
            # T-300 S3 起：B 臂整段没了 ⇒ 函数体里不许再有开关外壳，也不许再碰内联 SQL
            assert "_CREATIVE_LEGACY_SQL_AB" not in body, node.name + " 的 B 臂开关外壳没删净"
            assert "get_db()" not in body, node.name + " 还在走内联 SQL（get_db）"
    assert set(seen) == THREE_FAMILY_FUNCS, "三族函数集合不符: " + str(sorted(set(seen) ^ THREE_FAMILY_FUNCS))
    assert sum(seen.values()) == 0, "三族函数里仍有 _svc 残留: " + str(seen)


def test_a_no_family_left_on_the_getter() -> None:
    """T-295 收口：最后一族（revision + proseforge/anomalies）也迁走了，全文 getter 分支归零。"""
    src = Path(creative_api.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    # T-289（切片 4）已把 causality / emotions / item-trajectories 两族迁走，
    # T-291（切片 5）又迁走 voice 4 + story 3 共 7 处，
    # T-294（切片 6）再迁走 story 弧线 6 + pipeline 2 共 8 处，
    # 这里改点名**第 7 批**仍在 getter 上的族（revision 4 + proseforge/anomalies 3），断言强度不变。
    untouched = {
        "adapt_revision_findings", "plan_revision", "execute_revision", "full_revision_run",
        "get_chapter_review_report", "get_all_anomalies", "apply_preview_slot",
    }
    hit = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef) and node.name in untouched:
            body = ast.get_source_segment(src, node) or ""
            hit += 1
            assert "_svc = _creative_svc()" not in body, (
                node.name + " 第 7 批（T-295）已迁走，不该再用 getter"
            )
            assert "CREATIVE." in body, node.name + " 没有直连 CREATIVE"
    assert hit >= len(untouched), "未找到预期的已迁移函数（命中 " + str(hit) + "）"
    assert src.count("if _svc is not None") == 0, "creative 域已无 getter 分支（T-295 收口）"
    assert "B5 A/B 对照臂" not in src, "A/B 开关的说明注释已随 S8 删除"


def test_a_creative_local_is_thin_forward_only() -> None:
    """直连点不得复制业务逻辑：源码里不许出现 SQL / 游标 / 连接。"""
    src = Path(creative_local.__file__).read_text(encoding="utf-8")
    code_lines = [line for line in src.splitlines() if not line.strip().startswith("#")]
    for forbidden in ("SELECT ", "INSERT ", "UPDATE ", "DELETE ", "execute(", "get_standalone_db"):
        assert not any(forbidden in line for line in code_lines), (
            "creative_local 里出现了业务逻辑成分: " + forbidden
        )
    assert creative_local.CREATIVE.__class__ is CreativeService


# ---------------------------------------------------------------------------
# b：timeline 族（读 / 写 / 落库 / world_model 投影）
# ---------------------------------------------------------------------------
def test_b_timeline_read_contract(build_arm) -> None:
    a = build_arm("timeline_read")
    base_q = "/api/creative/timeline/list?novel_id=" + str(NOVEL_ID)

    body = assert_envelope(
        "timeline/list", a.request("GET", base_q),
        top_keys=TOP_KEYS_TOTAL, row_keys=TIMELINE_KEYS, count=3, total=3,
    )
    # 排序契约：ORDER BY sort_order ASC, created_at DESC —— 绝对值常量本身按该顺序排列
    assert [row["title"] for row in body["data"]] == ["夜战", "开篇", "余波"]
    assert_rows_equal("timeline/list", body, TIMELINE_ROWS_EXPECTED)
    # camelCase 映射与 NULL importance 都必须如实回传（读路径不做 COALESCE 填充）
    assert [row["importance"] for row in body["data"]] == ["medium", "high", None]
    assert all("emotionIntensity" in row and "causedBy" in row for row in body["data"])

    for query, idx, expected_titles in (
        ("&importance=high", [1], ["开篇"]),
        ("&importance=high,medium", [0, 1], ["夜战", "开篇"]),
        ("&importance=bogus", [0, 1, 2], ["夜战", "开篇", "余波"]),
        ("&importance=", [0, 1, 2], ["夜战", "开篇", "余波"]),
    ):
        got = assert_envelope(
            "timeline/list" + query, a.request("GET", base_q + query),
            top_keys=TOP_KEYS_TOTAL, row_keys=TIMELINE_KEYS, count=len(idx), total=len(idx),
        )
        assert [row["title"] for row in got["data"]] == expected_titles, query
        assert_rows_equal("timeline/list" + query, got, [TIMELINE_ROWS_EXPECTED[i] for i in idx])

    other = assert_envelope(
        "timeline/list-other-novel",
        a.request("GET", "/api/creative/timeline/list?novel_id=" + str(OTHER_NOVEL_ID)),
        top_keys=TOP_KEYS_TOTAL, row_keys=TIMELINE_KEYS, count=1, total=1,
    )
    assert other["data"][0]["title"] == "别作事件"
    assert other["data"][0]["novelId"] == str(OTHER_NOVEL_ID)
    assert other["data"][0]["importance"] == "normal"

    empty = assert_envelope(
        "timeline/list-empty", a.request("GET", "/api/creative/timeline/list?novel_id=123456789"),
        top_keys=TOP_KEYS_TOTAL, row_keys=TIMELINE_KEYS, count=0, total=0,
    )
    assert empty["data"] == []


def test_b_timeline_write_contract_and_landing(build_arm) -> None:
    a = build_arm("timeline_write")
    select = ("SELECT novel_id, title, description, time_label, chapter, event_type, "
              "caused_by, emotion_intensity, emotion_type, importance, sort_order "
              "FROM timeline_events WHERE id=?")

    create_body = {
        "novel_id": NOVEL_ID, "title": "新事件", "description": "写着写着天黑了",
        "time_label": "黄昏", "chapter": "9", "event_type": "twist",
        "caused_by": "夜战", "emotion_intensity": 9, "emotion_type": "震惊",
        "importance": "high",
    }
    created = assert_envelope(
        "timeline/create", a.request("POST", "/api/creative/timeline", create_body),
        top_keys=TOP_KEYS_SIMPLE,
    )
    data = assert_write_data("timeline/create", created, keys=TIMELINE_WRITE_KEYS, values={
        "id": VOLATILE, "novel_id": NOVEL_ID, "title": "新事件",
        "description": "写着写着天黑了", "time_label": "黄昏", "chapter": "9",
        "event_type": "twist", "caused_by": "夜战", "emotion_intensity": 9,
        "emotion_type": "震惊", "importance": "high", "sort_order": 0,
        "created_at": VOLATILE, "updated_at": VOLATILE,
    })
    event_id = data["id"]
    expected = (str(NOVEL_ID), "新事件", "写着写着天黑了", "黄昏", "9", "twist",
                "夜战", 9, "震惊", "high", 0)
    # 落库 SELECT 绝对值：响应字段必须与真正落库的行同源（B 臂删净后这是唯一证据链）
    assert tuple(a.rows(select, (event_id,))[0].values()) == expected
    assert a.rows("SELECT id FROM timeline_events WHERE title='新事件'")[0]["id"] == event_id

    update_body = {"title": "新事件-改", "time_label": "入夜", "sort_order": 5, "importance": "low"}
    updated = assert_envelope(
        "timeline/update", a.request("PUT", "/api/creative/timeline/" + str(event_id), update_body),
        top_keys=TOP_KEYS_SIMPLE,
    )
    assert set(updated["data"]) == {"id", "updated_fields"}, (
        "更新返回的 data 键集合: " + str(sorted(updated["data"]))
    )
    assert updated["data"]["id"] == event_id
    assert updated["data"]["updated_fields"] == update_body
    expected_u = (str(NOVEL_ID), "新事件-改", "写着写着天黑了", "入夜", "9", "twist",
                  "夜战", 9, "震惊", "low", 5)
    assert tuple(a.rows(select, (event_id,))[0].values()) == expected_u

    # 错误语义：更新不存在的 id ⇒ 404 + 固定文案；空 body ⇒ 200 且只回 id
    miss = a.request("PUT", "/api/creative/timeline/999999", update_body)
    assert miss.status_code == 404, "更新不存在的 id 必须 404"
    assert miss.json() == {"detail": "时序事件不存在"}
    noop = assert_envelope(
        "timeline/update-empty",
        a.request("PUT", "/api/creative/timeline/" + str(event_id), {}),
        top_keys=TOP_KEYS_SIMPLE,
    )
    assert noop["data"] == {"id": event_id}, "空 body 只回 id（不编造 updated_fields）"

    # DELETE：主表 + world_model.db 的 events/legacy 投影
    deleted = assert_envelope(
        "timeline/delete", a.request("DELETE", "/api/creative/timeline/" + str(event_id)),
        top_keys=TOP_KEYS_SIMPLE,
    )
    assert deleted["data"] == {"deleted_id": event_id, "world_model_synced": True}
    assert a.rows(select, (event_id,)) == []
    assert a.wm_rows(
        "SELECT id FROM legacy_id_map WHERE old_id=? AND old_table='timeline_events'", (str(event_id),)
    ) == [], "legacy_id_map 未同步删除"
    assert a.wm_rows("SELECT id FROM events WHERE name='新事件'") == [], "events 投影未按标题清理"


def test_b_timeline_delete_fixture_row_projection(build_arm) -> None:
    """删 fixture 预置的「开篇」：events 行 + legacy 行都要真的没了。"""
    a = build_arm("timeline_delete_fixture")
    a_id = a.rows("SELECT id FROM timeline_events WHERE title='开篇'")[0]["id"]
    assert len(a.wm_rows("SELECT id FROM events WHERE name='开篇'")) == 1, "fixture 没备好"

    body = assert_envelope(
        "timeline/delete(fixture)", a.request("DELETE", "/api/creative/timeline/" + str(a_id)),
        top_keys=TOP_KEYS_SIMPLE,
    )
    assert body["data"] == {"deleted_id": a_id, "world_model_synced": True}

    assert a.rows("SELECT id FROM timeline_events WHERE title='开篇'") == [], "主表没删掉"
    assert a.wm_rows("SELECT id FROM events WHERE name='开篇'") == [], "events 未同步删除"
    assert a.wm_rows(
        "SELECT id FROM legacy_id_map WHERE old_id='1' AND old_table='timeline_events'"
    ) == [], "timeline 的 legacy 映射未同步删除"
    # 别族的 legacy 行不许被误删
    assert len(a.wm_rows("SELECT id FROM legacy_id_map WHERE old_table='characters'")) == 1
    assert len(a.wm_rows("SELECT id FROM legacy_id_map WHERE old_table='items'")) == 1


def test_b_timeline_delete_without_events_table_is_not_synced(build_arm) -> None:
    """真实 world_model schema 里没有 events 表（真实表名是 events_index）⇒ 同步恒失败。

    creative_service.py::_DELETE_TARGETS["timeline_event"] 的 wm_entity_table="events"
    与 app/world_model/schema.py:126 的 CREATE TABLE events_index 不一致。用真实 schema
    （只有 entities_index/legacy_id_map/events_index）建库时，DELETE FROM events 抛
    "no such table: events"，被 except 吞掉 ⇒ world_model_synced=False，主表删了、
    world_model 侧的 legacy 投影**留在原地**。

    T-300 S3 删掉的内联 B 臂写的是同一条 SQL（DELETE FROM events WHERE name=?），
    所以这不是删除 B 臂引入的问题；本用例把它钉住，交给「world_model 投影」专项修（§27.10）。
    """
    a = build_arm("timeline_no_events", with_events=False)
    a_id = a.rows("SELECT id FROM timeline_events WHERE title='开篇'")[0]["id"]

    body = assert_envelope(
        "timeline/delete(no events table)",
        a.request("DELETE", "/api/creative/timeline/" + str(a_id)),
        top_keys=TOP_KEYS_SIMPLE,
    )
    assert body["data"]["world_model_synced"] is False, "表名不存在时 flag 必须是 False"
    assert body["data"]["deleted_id"] == a_id

    assert a.rows("SELECT id FROM timeline_events WHERE title='开篇'") == [], "主表应已删除"
    assert len(a.wm_rows(
        "SELECT id FROM legacy_id_map WHERE old_id='1' AND old_table='timeline_events'"
    )) == 1, "world_model 侧投影留在原地（三方不一致，已知缺陷）"


# ---------------------------------------------------------------------------
# c：items 族（读 / 写 / 落库 / world_model 三方一致）
# ---------------------------------------------------------------------------
def test_c_items_read_contract(build_arm) -> None:
    a = build_arm("items_read")

    q = "/api/creative/items/list?novel_id=" + str(NOVEL_ID)
    body = assert_envelope(
        "items/list", a.request("GET", q),
        top_keys=TOP_KEYS_SIMPLE, row_keys=ITEMS_KEYS, count=3,
    )
    assert [row["name"] for row in body["data"]] == ["断魂剑", "听雪灯", "残卷"], "排序契约：ORDER BY id ASC"
    assert_rows_equal("items/list", body, ITEMS_ROWS_EXPECTED)
    # 三行的 or-默认分支：NULL category/rarity/status 必须变成默认值
    assert [row["category"] for row in body["data"]] == ["武器", "杂物", "装备"]
    assert [row["rarity"] for row in body["data"]] == ["传说", "普通", "普通"]
    assert [row["status"] for row in body["data"]] == ["已获取", "未获取", "未获取"]
    assert all("subCategory" in row and "ownerId" in row for row in body["data"])

    other = assert_envelope(
        "items/list-other-novel",
        a.request("GET", "/api/creative/items/list?novel_id=" + str(OTHER_NOVEL_ID)),
        top_keys=TOP_KEYS_SIMPLE, row_keys=ITEMS_KEYS, count=1,
    )
    assert other["data"][0]["name"] == "别作道具"

    empty = assert_envelope(
        "items/list-empty",
        a.request("GET", "/api/creative/items/list?novel_id=123456789"),
        top_keys=TOP_KEYS_SIMPLE, row_keys=ITEMS_KEYS, count=0,
    )
    assert empty["data"] == []


def test_c_items_write_contract_and_landing(build_arm) -> None:
    """create / update 的落库 + 三方投影（含"写族不同步 world_model"这一既有事实）。"""
    a = build_arm("items_write")
    select = ("SELECT novel_id, name, icon, category, sub_category, rarity, effect, acquisition, "
              "status, owner_id, location_id FROM items WHERE id=?")

    create_body = {
        "novel_id": NOVEL_ID, "name": "孤品", "icon": "gem", "category": "宝物",
        "sub_category": "玉", "rarity": "稀世", "effect": "护体", "acquisition": "拍卖",
        "status": "已获取", "owner_id": "char_2", "location_id": "loc_2",
    }
    created = assert_envelope(
        "items/create", a.request("POST", "/api/creative/items", create_body),
        top_keys=TOP_KEYS_SIMPLE,
    )
    data = assert_write_data("items/create", created, keys=ITEM_WRITE_KEYS, values={
        "id": VOLATILE, "novelId": NOVEL_ID, "name": "孤品", "icon": "gem", "category": "宝物",
        "subCategory": "玉", "rarity": "稀世", "effect": "护体", "acquisition": "拍卖",
        "status": "已获取", "ownerId": "char_2", "locationId": "loc_2",
        "createdAt": VOLATILE, "updatedAt": VOLATILE,
    })
    item_id = data["id"]
    expected = (str(NOVEL_ID), "孤品", "gem", "宝物", "玉", "稀世", "护体", "拍卖",
                "已获取", "char_2", "loc_2")
    assert tuple(a.rows(select, (item_id,))[0].values()) == expected

    # 三方一致实测：create 之后 app.db 有行，但 world_model 的 entities_index /
    # legacy_id_map **一条都没有**（服务不做 create 同步 —— 既有事实）
    assert a.rows("SELECT id FROM items WHERE id=?", (item_id,)) != [], "app.db 没落库"
    assert a.wm_rows("SELECT id FROM entities_index WHERE name='孤品'") == [], "create 不该同步 world_model"
    assert a.wm_rows(
        "SELECT id FROM legacy_id_map WHERE old_id=? AND old_table='items'", (str(item_id),)
    ) == [], "create 不该写 legacy 映射"

    update_body = {"name": "孤品-改", "rarity": "绝品", "status": "已消耗"}
    updated = assert_envelope(
        "items/update", a.request("PUT", "/api/creative/items/" + str(item_id), update_body),
        top_keys=TOP_KEYS_SIMPLE,
    )
    # 更新返回的是**整行**（回查之后 camelCase）；novelId 来自 DB 的 TEXT 列 ⇒ 字符串
    assert_write_data("items/update", updated, keys=ITEM_WRITE_KEYS, values={
        "id": item_id, "novelId": str(NOVEL_ID), "name": "孤品-改", "icon": "gem",
        "category": "宝物", "subCategory": "玉", "rarity": "绝品", "effect": "护体",
        "acquisition": "拍卖", "status": "已消耗", "ownerId": "char_2", "locationId": "loc_2",
        "createdAt": VOLATILE, "updatedAt": VOLATILE,
    })
    expected_u = (str(NOVEL_ID), "孤品-改", "gem", "宝物", "玉", "绝品", "护体", "拍卖",
                  "已消耗", "char_2", "loc_2")
    assert tuple(a.rows(select, (item_id,))[0].values()) == expected_u
    assert a.wm_rows("SELECT id FROM entities_index WHERE name='孤品-改'") == [], (
        "update 也不做 world_model 同步（既有事实）"
    )

    # 错误语义：更新不存在的 id ⇒ 404；空 body ⇒ 400
    miss = a.request("PUT", "/api/creative/items/999999", update_body)
    assert miss.status_code == 404
    assert miss.json() == {"detail": "道具不存在"}
    empty_upd = a.request("PUT", "/api/creative/items/" + str(item_id), {})
    assert empty_upd.status_code == 400
    assert empty_upd.json() == {"detail": "没有需要更新的字段"}

    # DELETE 的写路径投影另在 test_c_items_delete_projection_three_way 里逐条钉住
    deleted = assert_envelope(
        "items/delete(new)", a.request("DELETE", "/api/creative/items/" + str(item_id)),
        top_keys=TOP_KEYS_SIMPLE,
    )
    assert deleted["data"] == {"deleted_id": item_id, "world_model_synced": True}
    assert a.rows("SELECT id FROM items WHERE id=?", (item_id,)) == []


def test_c_items_delete_projection_three_way(build_arm) -> None:
    """删 fixture 里的「断魂剑」：app.db 主表 / entities_index / legacy_id_map 三方必须一致。"""
    a = build_arm("items_delete")
    item_id = a.rows("SELECT id FROM items WHERE name='断魂剑'")[0]["id"]
    assert len(a.wm_rows("SELECT id FROM entities_index WHERE name='断魂剑'")) == 1, "fixture 没备好"
    assert len(a.wm_rows("SELECT id FROM legacy_id_map WHERE old_table='items'")) == 1

    body = assert_envelope(
        "items/delete(fixture)", a.request("DELETE", "/api/creative/items/" + str(item_id)),
        top_keys=TOP_KEYS_SIMPLE,
    )
    assert body["data"] == {"deleted_id": item_id, "world_model_synced": True}

    assert a.rows("SELECT id FROM items WHERE name='断魂剑'") == [], "app.db 主表没删掉"
    assert a.wm_rows(
        "SELECT id FROM entities_index WHERE name='断魂剑' AND entity_type='item' AND branch_id='main'"
    ) == [], "entities_index 未同步删除"
    assert a.wm_rows(
        "SELECT id FROM legacy_id_map WHERE old_id=? AND old_table='items'", (str(item_id),)
    ) == [], "legacy_id_map 未同步删除"
    # 别族 legacy 行不许误删
    assert len(a.wm_rows("SELECT id FROM legacy_id_map WHERE old_table='characters'")) == 1
    assert len(a.wm_rows("SELECT id FROM legacy_id_map WHERE old_table='timeline_events'")) == 1


def test_c_world_model_synced_means_conn_and_commit_only(build_arm) -> None:
    """钉住 world_model_synced 的**现状**语义：只表示「连接能开 + commit 成功」。

    它不代表「真的删到了行」，也不代表 world_model 与主表一致。本批不改语义（避免和
    业务口径混在一起），只把现状钉住 —— 将来改成「按 affected rows 汇报」时这条会红，
    红得正是地方。
    """
    a = build_arm("wm_semantics")

    # 情形 1：world_model 里根本没有这个名字、也没有 legacy 映射 ⇒ 删不到任何行，
    #         但 flag 仍是 True（连接开得起来 + commit 成功即算「同步成功」）。
    create_body = {"novel_id": NOVEL_ID, "name": "从来没有被索引过", "category": "杂物"}
    new_id = a.request("POST", "/api/creative/items", create_body).json()["data"]["id"]
    assert a.wm_rows("SELECT id FROM entities_index WHERE name='从来没有被索引过'") == []
    assert a.wm_rows("SELECT id FROM legacy_id_map WHERE old_id=? AND old_table='items'",
                     (str(new_id),)) == []
    body = assert_envelope(
        "items/delete(未索引)", a.request("DELETE", "/api/creative/items/" + str(new_id)),
        top_keys=TOP_KEYS_SIMPLE,
    )
    assert body["data"]["world_model_synced"] is True, (
        "现状：一行都没删到，flag 仍为 True —— 它只表示连接 + commit 成功"
    )

    # 情形 2：真的有 legacy 映射与实体行（fixture 的断魂剑）⇒ flag 同样 True。
    #         两种情形的 flag 完全一样 ⇒ 调用方无法从它区分「真删到」与「什么都没删」。
    fid = a.rows("SELECT id FROM items WHERE name='断魂剑'")[0]["id"]
    real = assert_envelope(
        "items/delete(已索引)", a.request("DELETE", "/api/creative/items/" + str(fid)),
        top_keys=TOP_KEYS_SIMPLE,
    )
    assert real["data"]["world_model_synced"] is True
    assert a.wm_rows("SELECT id FROM entities_index WHERE name='断魂剑'") == [], "这一次真的删到了行"

    # 情形 3：作品压根没有 world_model.db ⇒ 连接打不开 ⇒ flag False
    no_wm_id = a.rows("SELECT id FROM items WHERE novel_id=?", (str(NO_WM_NOVEL_ID),))[0]["id"]
    body3 = assert_envelope(
        "items/delete(无 world_model.db)",
        a.request("DELETE", "/api/creative/items/" + str(no_wm_id)),
        top_keys=TOP_KEYS_SIMPLE,
    )
    assert body3["data"]["world_model_synced"] is False, "没有 world_model.db 时 flag 必须是 False"
    assert a.rows("SELECT id FROM items WHERE id=?", (no_wm_id,)) == [], "主表删除与同步失败无关（非致命）"


# ---------------------------------------------------------------------------
# d：linkages 族（只读）
# ---------------------------------------------------------------------------
def test_d_linkages_contract(build_arm) -> None:
    a = build_arm("linkages_read")
    q = "/api/creative/linkages/list?novel_id=" + str(NOVEL_ID)

    body = assert_envelope(
        "linkages/list", a.request("GET", q),
        top_keys=TOP_KEYS_SIMPLE, row_keys=LINKAGE_KEYS, count=2,
    )
    assert [row["element_type"] for row in body["data"]] == ["item", "character"], (
        "排序契约：ORDER BY created_at DESC"
    )
    assert_rows_equal("linkages/list", body, LINKAGES_ROWS_EXPECTED)

    for query, idx in (
        ("&chapter_id=1", [1]),
        ("&element_type=item", [0]),
        ("&chapter_id=1&element_type=character", [1]),
        ("&element_type=character&chapter_id=2", []),
    ):
        got = assert_envelope(
            "linkages/list" + query, a.request("GET", q + query),
            top_keys=TOP_KEYS_SIMPLE, row_keys=LINKAGE_KEYS, count=len(idx),
        )
        assert_rows_equal("linkages/list" + query, got, [LINKAGES_ROWS_EXPECTED[i] for i in idx])
        if idx:
            # creative_linkages.novel_id 是 TEXT 列 ⇒ 原样回字符串（不做类型归一）
            assert got["data"][0]["novel_id"] == str(NOVEL_ID)

    other = assert_envelope(
        "linkages/list-other-novel",
        a.request("GET", "/api/creative/linkages/list?novel_id=" + str(OTHER_NOVEL_ID)),
        top_keys=TOP_KEYS_SIMPLE, row_keys=LINKAGE_KEYS, count=1,
    )
    assert other["data"][0]["snippet"] == "别作"


# ---------------------------------------------------------------------------
# e：方向性断言 —— 必须真的调 CREATIVE，且一次都不许走内联 SQL
# ---------------------------------------------------------------------------
CALLS_EXPECTED = frozenset({
    "list_timeline", "create_timeline", "update_timeline", "delete_timeline_event",
    "list_items", "create_item", "update_item", "delete_item",
    "list_linkages",
})


def _exercise_all_nine(arm) -> None:
    """把三族 9 个端点全打一遍（timeline 读/写/改/删、items 读/写/改/删、linkages 读）。"""
    assert arm.request("GET", "/api/creative/timeline/list?novel_id=" + str(NOVEL_ID)).status_code == 200
    assert arm.request("POST", "/api/creative/timeline",
                       {"novel_id": NOVEL_ID, "title": "方向校验事件"}).status_code == 200
    t_id = arm.rows("SELECT id FROM timeline_events WHERE title='方向校验事件'")[0]["id"]
    assert arm.request("PUT", "/api/creative/timeline/" + str(t_id),
                       {"title": "方向校验事件-改"}).status_code == 200
    assert arm.request("DELETE", "/api/creative/timeline/" + str(t_id)).status_code == 200

    assert arm.request("GET", "/api/creative/items/list?novel_id=" + str(NOVEL_ID)).status_code == 200
    assert arm.request("POST", "/api/creative/items",
                       {"novel_id": NOVEL_ID, "name": "方向校验道具"}).status_code == 200
    i_id = arm.rows("SELECT id FROM items WHERE name='方向校验道具'")[0]["id"]
    assert arm.request("PUT", "/api/creative/items/" + str(i_id),
                       {"name": "方向校验道具-改"}).status_code == 200
    assert arm.request("DELETE", "/api/creative/items/" + str(i_id)).status_code == 200

    assert arm.request("GET", "/api/creative/linkages/list?novel_id=" + str(NOVEL_ID)).status_code == 200


def test_e_must_call_creative_even_in_legacy_mode(build_arm) -> None:
    """反向验证的抓手（§27.9 的方法论坑）+「B 臂真的没了」的正面证据。

    只做字段断言时，把调用点改回内联写照样能绿（自己和自己比当然相等）。这条要的是
    **调用方向**的证据：9 个端点必须逐个调到 CREATIVE 上的对应方法，get_db() 0 次。

    加强点：arm 恒定把 _CREATIVE_LEGACY_SQL_AB 置 True（legacy 模式）。旧版这条只能
    证明「True 时走内联」；三族 B 臂删净后，True 也照样直连 CREATIVE —— 开关对这三族
    失效，正是删净的证明。
    """
    spy = _SpyCreative()
    db_calls = [0]
    a = build_arm("spy", spy=spy, db_calls=db_calls)

    _exercise_all_nine(a)

    missing = CALLS_EXPECTED - set(spy.calls)
    assert not missing, (
        "没有直连这些 CREATIVE 方法（调用点被改回内联写了？）: " + str(sorted(missing))
    )
    assert set(spy.calls) == CALLS_EXPECTED, "调用集合多出了别的服务方法: " + str(sorted(spy.calls))
    assert db_calls[0] == 0, "不许再走内联 SQL（get_db 被调 " + str(db_calls[0]) + " 次）"
    # S8 之后更强：每次调 CREATIVE 时那个开关**已经不存在**（连置 True 的对象都没有）
    assert spy.flags and all(flag is False for flag in spy.flags), (
        "记账代理记录的「开关是否还挂着」应恒为 False: " + str(spy.flags)
    )


def test_e_local_singleton_is_the_only_source_of_truth(build_arm) -> None:
    """影子服务顶替 CREATIVE ⇒ 三族读端点必须真的调到它（证明没有第二真源/内联旁路）。

    S8 之前影子是从内核解析点注入、再证明它零调用；注入点删除后那样写会恒真，
    改成**正向**证据：影子接管 CREATIVE 后端点必须跟着换源 —— 若结果仍来自别处（内联 SQL），
    这里就红。字段级绝对值断言仍由 b/c/d 段用正常 arm 全量钉住，一条不少。
    """
    decoy = _DecoyCreative()
    a = build_arm("decoy_singleton", decoy=decoy)
    for path in (
        "/api/creative/timeline/list?novel_id=" + str(NOVEL_ID),
        "/api/creative/items/list?novel_id=" + str(NOVEL_ID),
        "/api/creative/linkages/list?novel_id=" + str(NOVEL_ID),
    ):
        try:
            a.request("GET", path)  # 影子喂回的形状不合法时端点可能报错 —— 也算「确实经过它」
        except Exception:
            pass
    assert len(decoy.calls) == 3, "三族读端点必须逐个经过本地 CREATIVE（实为 " + str(decoy.calls) + "）"


# ---------------------------------------------------------------------------
# f：灵敏度（证明上面的显式期望不是空转）——少字段 / 改值 / 少顶层键 / 少一行必须红
# ---------------------------------------------------------------------------
def test_f_contract_catches_missing_field(build_arm) -> None:
    a = build_arm("sensitivity_field")
    good = a.request("GET", "/api/creative/items/list?novel_id=" + str(NOVEL_ID)).json()
    drifted = {
        "code": good["code"], "message": good["message"],
        "data": [{k: v for k, v in row.items() if k != "subCategory"} for row in good["data"]],
    }
    with pytest.raises(AssertionError) as excinfo:
        assert_envelope("漂移/字段缺失", _StubResponse(drifted),
                        top_keys=TOP_KEYS_SIMPLE, row_keys=ITEMS_KEYS, count=3)
    assert "键集合" in str(excinfo.value), str(excinfo.value)


def test_f_contract_catches_value_drift(build_arm) -> None:
    a = build_arm("sensitivity_value")
    good = assert_envelope(
        "sensitivity/value",
        a.request("GET", "/api/creative/timeline/list?novel_id=" + str(NOVEL_ID)),
        top_keys=TOP_KEYS_TOTAL, row_keys=TIMELINE_KEYS, count=3, total=3,
    )
    assert_rows_equal("sensitivity/value(基线)", good, TIMELINE_ROWS_EXPECTED)

    drifted = {
        "code": good["code"], "message": good["message"], "total": good["total"],
        "data": [dict(row) for row in good["data"]],
    }
    drifted["data"][0]["title"] = "被人悄悄改过的标题"
    with pytest.raises(AssertionError) as excinfo:
        assert_rows_equal("漂移/值不等", drifted, TIMELINE_ROWS_EXPECTED)
    assert "逐字段" in str(excinfo.value), str(excinfo.value)

    # 类型/空值漂移同样必须红：importance 从 None 变成 "normal" 会让
    # 「读路径不做 COALESCE 填充」这条契约失守
    drifted2 = {
        "code": good["code"], "message": good["message"], "total": good["total"],
        "data": [dict(row) for row in good["data"]],
    }
    drifted2["data"][2]["importance"] = "normal"
    with pytest.raises(AssertionError):
        assert_rows_equal("漂移/NULL importance", drifted2, TIMELINE_ROWS_EXPECTED)


def test_f_contract_catches_top_key_and_count_drift(build_arm) -> None:
    a = build_arm("sensitivity_envelope")
    good = a.request("GET", "/api/creative/timeline/list?novel_id=" + str(NOVEL_ID)).json()

    keyless = {k: v for k, v in good.items() if k != "total"}
    with pytest.raises(AssertionError) as excinfo:
        assert_envelope("漂移/顶层键缺失", _StubResponse(keyless), top_keys=TOP_KEYS_TOTAL)
    assert "顶层键集合" in str(excinfo.value), str(excinfo.value)

    short = {**good, "data": good["data"][:2], "total": 2}
    with pytest.raises(AssertionError) as excinfo2:
        assert_envelope("漂移/少一行", _StubResponse(short),
                        top_keys=TOP_KEYS_TOTAL, count=3, total=3)
    assert "条数" in str(excinfo2.value), str(excinfo2.value)

    wrong_total = {**good, "total": 99}
    with pytest.raises(AssertionError) as excinfo3:
        assert_envelope("漂移/total 不符", _StubResponse(wrong_total),
                        top_keys=TOP_KEYS_TOTAL, total=3)
    assert "total" in str(excinfo3.value), str(excinfo3.value)


def test_f_contract_catches_write_field_drift(build_arm) -> None:
    a = build_arm("sensitivity_write")
    created = a.request("POST", "/api/creative/items",
                        {"novel_id": NOVEL_ID, "name": "灵敏度道具"}).json()
    assert_write_data("基线/写路径", created, keys=ITEM_WRITE_KEYS, values={
        "id": VOLATILE, "novelId": NOVEL_ID, "name": "灵敏度道具",
        "createdAt": VOLATILE, "updatedAt": VOLATILE,
    })

    drifted = {**created, "data": {**created["data"], "status": "编造的状态"}}
    with pytest.raises(AssertionError) as excinfo:
        assert_write_data("漂移/写路径改值", drifted, keys=ITEM_WRITE_KEYS, values={
            "id": VOLATILE, "novelId": NOVEL_ID, "name": "灵敏度道具", "status": "未获取",
            "createdAt": VOLATILE, "updatedAt": VOLATILE,
        })
    assert "status" in str(excinfo.value), str(excinfo.value)

    missing = {**created, "data": {k: v for k, v in created["data"].items() if k != "locationId"}}
    with pytest.raises(AssertionError) as excinfo2:
        assert_write_data("漂移/写路径少键", missing, keys=ITEM_WRITE_KEYS, values={"id": VOLATILE})
    assert "键集合" in str(excinfo2.value), str(excinfo2.value)

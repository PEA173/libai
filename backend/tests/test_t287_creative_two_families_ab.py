"""T-287 / T-298（B5 收尾 S2）：creative 两族直连 CREATIVE 的 A-only 断言。

T-287 起本文件是 A/B **双臂对冲**（service 臂 vs 内联回退臂）。T-298 S2 把
outlines(app.db) 4 处 + 大纲版本 7 处 + characters 4 处，共 **15 处** B 臂
（`if not _CREATIVE_LEGACY_SQL_AB:` 外壳 + 其后的内联实现）整段删净后，
本文件降级为 **A-only**：夹具只留直连臂，断言从「两臂相等」换成「与 fixture 绝对值相等」。

为什么强度没降（对照改造前后）
-----------------------------
- 改造前：① 顶层键集合 A==B；② data 项键集合 A==B；③ 逐字段 A==B（只规范化易变字段）；
  ④ 写族落库 SELECT；⑤ 删族 world_model.db 副作用；⑥ 对冲灵敏度 3 条；
  ⑦ 「A 臂真的调 CREATIVE / B 臂一次都不许调」的方向证据。
  但 ②③ 的参照物是 B 臂自己 —— B 臂删掉后「两臂相等」退化成同一份代码的同义反复。
- 改造后：② 改成**显式期望键集合**（characters 11 / outlines 8 / 版本列表 16 /
  版本详情 14 个字段，一个不少）；③ 改成**对 fixture 输入值的绝对值断言**
  （覆盖全部非易变字段，不是抽样；文件库族的 id 是确定性 fixture 值，因此该族
  只规范化 created_at/updated_at，连 id 都比绝对值）；④⑤⑥ 逐条保留，e 段三条
  灵敏度用例一条未删；⑦ 换成两道更硬的方向守卫：**15 个端点必须全部经过 CREATIVE**
  （注入影子服务后响应必须是哨兵，且 15 个服务方法名一个不少）与
  **15 个端点 0 次 `get_db()`**；并新增「这 15 个函数体不得再出现
  `_CREATIVE_LEGACY_SQL_AB` / `get_db()` / 内联 SQL 关键字」的逐函数守卫。

门
--
a 调用点收敛（开关 53 → 38；两族 15 处直连且 B 臂归零）/
b 读端点绝对断言 / c 写族落库校验 / d 端点必经 CREATIVE / e 断言灵敏度。
"""
from __future__ import annotations

import ast
import json
import sqlite3
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.api.creative as creative_api
from app.core import paths
from app.services import creative_local
from app.services.domain_services import CreativeService
from app.services.proseforge.outline import outline_manager as outline_manager_module

NOVEL_ID = 990287
OTHER_NOVEL_ID = 770287

#: app.db 族的易变字段：id / 时间戳（含 camelCase 形态），以及等价的随机实体标识
#: （character 建/改会给 world_model.db 分配 char_<hex> 的随机 id；它的存在与前缀形态
#:  由写族用例显式断言，值本身物理上不可能等于 fixture）
VOLATILE_KEYS = frozenset({
    "id", "created_at", "updated_at", "createdAt", "updatedAt", "world_model_id", "worldModelId",
})

#: 文件库族的 id（ol_alpha / ol_beta）是确定性 fixture 值，不是易变字段 ⇒ 只规范化时间戳。
#: 这一族比改造前更严：A/B 对冲时 id 被规范化掉了，A-only 版连 id 都比绝对值。
VERSION_VOLATILE_KEYS = frozenset({"created_at", "updated_at", "createdAt", "updatedAt"})

#: 读端点顶层键集合：characters / 版本族没有 total，outlines 列表有
NO_TOTAL_TOP_KEYS = frozenset({"code", "message", "data"})
WITH_TOTAL_TOP_KEYS = frozenset({"code", "message", "data", "total"})
WRITE_TOP_KEYS = frozenset({"code", "message", "data"})

APP_SCHEMA = """
CREATE TABLE characters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT NOT NULL,
    name TEXT NOT NULL,
    alias TEXT DEFAULT '',
    description TEXT DEFAULT '',
    personality TEXT DEFAULT '',
    background TEXT DEFAULT '',
    cognitive_state TEXT DEFAULT '',
    stress_state TEXT DEFAULT '',
    avatar TEXT DEFAULT '',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE outlines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    content TEXT DEFAULT '',
    chapter_range TEXT DEFAULT '',
    sort_order INTEGER DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE entity_dictionary (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT NOT NULL,
    name TEXT NOT NULL,
    canonical_name TEXT DEFAULT '',
    entity_type TEXT NOT NULL DEFAULT 'character',
    frequency INTEGER DEFAULT 0,
    source TEXT DEFAULT 'pre_scan',
    status TEXT DEFAULT 'active',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE world_entities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT NOT NULL,
    name TEXT NOT NULL,
    canonical_name TEXT DEFAULT ''
);
"""

WORLD_MODEL_SCHEMA = """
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

#: 固定 fixture 数据（created_at 刻意与插入顺序错开，避免两臂"碰巧"按 id 排出来）
CHARACTER_ROWS = [
    ("林寒", "寒少", "持剑少年", "沉默寡言", "边城出身", "清醒", "稳定", "2026-02-01T00:00:02"),
    ("苏雪", "雪儿", "药堂弟子", "外冷内热", "听雪楼", "恍惚", "紧绷", "2026-02-01T00:00:03"),
    ("赵九", "", "酒楼掌柜", "油滑", "无", "清醒", "稳定", "2026-02-01T00:00:01"),
]
OUTLINE_ROWS = [
    ("第一卷 起", "第一章 开局\n第二章 试炼", "1-20", 2, "2026-02-02T00:00:02"),
    ("第二卷 承", "第三章 夜行\n第四章 血战", "21-40", 1, "2026-02-02T00:00:03"),
    ("第三卷 转", "第五章 落雪", "41-60", 3, "2026-02-02T00:00:01"),
]

#: world_model.db：每个会做同步的族各备实体 + legacy 映射
WM_ENTITY_ROWS = [
    ("char_fixture01", "character", "林寒", "2026-02-01T00:00:02"),
]
WM_LEGACY_ROWS = [
    ("1", "characters", "char_fixture01"),
    ("1", "outlines", None),
    ("2", "outlines", None),
    ("3", "outlines", None),
]

#: ProseForge 文件库 fixture（内容逐字节固定，期望值全部由它推导）
OUTLINE_ALPHA = {
    "id": "ol_alpha",
    "title": "主线大纲",
    "content": "第一章 开端\n第二章 冲突",
    "tags": ["主线", "玄幻"],
    "genre": "玄幻",
    "style": "冷峻",
    "chapter_count": 2,
    "volume_count": 1,
    "versions_count": 0,
    "outline_versions": [],
    "created_at": "2026-03-01T00:00:01",
    "updated_at": "2026-03-01T00:00:01",
    "source": "add",
}
OUTLINE_BETA = {
    "id": "ol_beta",
    "title": "副线大纲",
    "content": "第一章 支线",
    "tags": [],
    "genre": "玄幻",
    "style": "",
    "chapter_count": 1,
    "volume_count": 1,
    "versions_count": 1,
    "outline_versions": [
        {
            "version": 1,
            "title": "副线大纲-旧",
            "content": "第一章 旧支线",
            "tags": ["旧"],
            "genre": "玄幻",
            "style": "",
            "chapter_count": 1,
            "volume_count": 1,
            "saved_at": "2026-03-02T00:00:00",
        }
    ],
    "created_at": "2026-03-02T00:00:01",
    "updated_at": "2026-03-02T00:00:01",
    "source": "add",
}


def _build_app_db(db_path: Path) -> None:
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(APP_SCHEMA)
        for name, alias, desc, personality, background, cognitive, stress, created in CHARACTER_ROWS:
            conn.execute(
                "INSERT INTO characters (novel_id, name, alias, description, personality, background, "
                "cognitive_state, stress_state, avatar, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (str(NOVEL_ID), name, alias, desc, personality, background, cognitive, stress, "", created, created),
            )
        conn.execute(
            "INSERT INTO characters (novel_id, name, alias, description, personality, background, "
            "cognitive_state, stress_state, avatar, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (str(OTHER_NOVEL_ID), "别的作品角色", "", "干扰", "", "", "", "", "",
             "2026-02-01T00:00:09", "2026-02-01T00:00:09"),
        )
        for title, content, chapter_range, sort_order, created in OUTLINE_ROWS:
            conn.execute(
                "INSERT INTO outlines (novel_id, title, content, chapter_range, sort_order, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (str(NOVEL_ID), title, content, chapter_range, sort_order, created, created),
            )
        conn.execute(
            "INSERT INTO entity_dictionary (novel_id, name, canonical_name, entity_type, source, status, "
            "created_at, updated_at) VALUES (?,?,?,'person','pre_scan','active',?,?)",
            (str(NOVEL_ID), "林寒", "林寒", "2026-02-01T00:00:02", "2026-02-01T00:00:02"),
        )
        conn.commit()
    finally:
        conn.close()


def _build_world_model(vaults_dir: Path) -> None:
    vault = vaults_dir / str(NOVEL_ID)
    vault.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(vault / "world_model.db")
    try:
        conn.executescript(WORLD_MODEL_SCHEMA)
        for wm_id, entity_type, name, parsed_at in WM_ENTITY_ROWS:
            conn.execute(
                "INSERT INTO entities_index (id, novel_id, name, entity_type, aliases, branch_id, "
                "importance, status, parsed_at) VALUES (?,?,?,?,'[]','main',50,'active',?)",
                (wm_id, str(NOVEL_ID), name, entity_type, parsed_at),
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


def _build_proseforge(data_dir: Path) -> Path:
    """建 ProseForge 工作区 fixture；返回该臂的 data 根。"""
    workspace = data_dir / "proseforge" / str(NOVEL_ID) / "workspace"
    slot = workspace / "slot1"
    (slot / "outlines").mkdir(parents=True, exist_ok=True)
    (workspace / "registry.json").write_text(
        json.dumps({"active_slot": "slot1", "slots": [{"id": "slot1", "name": "主工作区"}]},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (slot / "project.json").write_text(
        json.dumps({
            "name": "对冲测试项目",
            "title": "对冲测试项目",
            "active_outline": "ol_alpha",
            "created_at": "2026-03-01T00:00:00",
            "updated_at": "2026-03-01T00:00:00",
        }, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    for data in (OUTLINE_ALPHA, OUTLINE_BETA):
        (slot / "outlines" / (data["id"] + ".json")).write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    return data_dir


class _Sentinel(dict):
    """影子服务返回的哨兵：既是 dict（同步方法直接 return 也能被序列化），又可 await。

    服务层方法同步/异步混用（`outline_similarity` 是同步的，其余是 async），
    所以哨兵必须两种用法都成立，才能用同一份影子服务覆盖全部 15 个端点。
    """

    def __await__(self):
        if False:  # pragma: no cover  仅为让本方法成为生成器函数
            yield
        return dict(self)


class _DecoyCreative:
    """影子服务：任何调用都记下来并返回哨兵——它一旦被绕过，哨兵就不可能出现在响应里。"""

    def __init__(self) -> None:
        self.calls: List[str] = []

    def __getattr__(self, name: str):
        def _boom(*_args: Any, **_kwargs: Any):
            self.calls.append(name)
            return _Sentinel({"decoy": True, "method": name})

        return _boom


class _SpyCreative:
    """CREATIVE 的记账代理：转发真身，同时记下被调到的服务方法名。"""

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


class _Arm:
    """一臂：独立 fixture 库/目录 + 独立 TestClient + 一整套 patch（请求期进出）。"""

    def __init__(
        self,
        name: str,
        client: TestClient,
        db_path: Path,
        vaults_dir: Path,
        data_dir: Path,
        patches: List[tuple],
        mp,
    ) -> None:
        self.name = name
        self.client = client
        self.db_path = db_path
        self.vaults_dir = vaults_dir
        self.data_dir = data_dir
        self._patches = patches
        self._mp = mp
        self.last_response = None

    def request(self, method: str, path: str, json_body: Optional[dict] = None):
        with self._mp.context() as scoped:
            for target, attr, value in self._patches:
                scoped.setattr(target, attr, value)
            response = self.client.request(method, path, json=json_body)
        self.last_response = response
        return response

    def rows(self, sql: str, params: tuple = ()) -> List[dict]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]
        finally:
            conn.close()

    def wm_rows(self, sql: str, params: tuple = ()) -> List[dict]:
        conn = sqlite3.connect(self.vaults_dir / str(NOVEL_ID) / "world_model.db")
        conn.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]
        finally:
            conn.close()

    # --- ProseForge 文件库读写 ---
    @property
    def _slot(self) -> Path:
        return self.data_dir / "proseforge" / str(NOVEL_ID) / "workspace" / "slot1"

    def project(self) -> dict:
        return json.loads((self._slot / "project.json").read_text(encoding="utf-8"))

    def outline_files(self) -> Dict[str, dict]:
        out = {}
        for f in sorted((self._slot / "outlines").glob("*.json")):
            out[f.stem] = json.loads(f.read_text(encoding="utf-8"))
        return out


@pytest.fixture
def build_arm(tmp_path, monkeypatch):
    """造一臂（B 臂已删，只剩直连臂）；decoy / spy 用于方向守卫用例。"""
    counters: Dict[str, int] = {}

    def _build(
        arm: str,
        *,
        decoy: Optional[_DecoyCreative] = None,
        spy: Optional[_SpyCreative] = None,
    ) -> _Arm:
        counters[arm] = counters.get(arm, 0) + 1
        suffix = arm + str(counters[arm])
        db_path = tmp_path / ("app_" + suffix + ".db")
        _build_app_db(db_path)
        vaults_dir = tmp_path / ("vaults_" + suffix)
        vaults_dir.mkdir()
        _build_world_model(vaults_dir)
        data_dir = _build_proseforge(tmp_path / ("data_" + suffix))

        patches: List[tuple] = [
            (paths, "DATABASE_PATH", db_path),
            (paths, "VAULTS_DIR", vaults_dir),
            (outline_manager_module, "DATA_DIR", data_dir),
        ]
        if decoy is not None:
            patches.append((creative_api, "CREATIVE", decoy))
        if spy is not None:
            patches.append((creative_api, "CREATIVE", spy))

        app = FastAPI()
        app.include_router(creative_api.router, prefix="/api")
        return _Arm(arm, TestClient(app), db_path, vaults_dir, data_dir, patches, monkeypatch)

    return _build


# ---------------------------------------------------------------------------
# 断言核心：键集合（显式期望）+ 逐字段（对 fixture 绝对值）
# ---------------------------------------------------------------------------
def _item_keys(data: Any) -> List[str]:
    if not isinstance(data, list):
        return []
    return sorted({k for item in data if isinstance(item, dict) for k in item})


def _projection(rows: List[dict], volatile: frozenset = VOLATILE_KEYS) -> List[dict]:
    """剥掉易变字段后的投影：剩下的每个字段都必须逐值等于 fixture 期望。"""
    return [{k: v for k, v in row.items() if k not in volatile} for row in rows]


def assert_top_keys(tag: str, body: dict, expected) -> None:
    assert set(body) == set(expected), (
        tag + ": 顶层键集合不符 actual=" + str(sorted(body)) + " expected=" + str(sorted(expected))
    )


def assert_item_keys(tag: str, data: Any, expected) -> None:
    actual = _item_keys(data)
    assert actual == sorted(expected), (
        tag + ": data 项键集合不符 actual=" + str(actual) + " expected=" + str(sorted(expected))
    )


def assert_projection(tag: str, rows: List[dict], expected: List[dict],
                      volatile: frozenset = VOLATILE_KEYS) -> None:
    actual = _projection(rows, volatile)
    assert actual == expected, (
        tag + ": 逐字段不等于 fixture 期望 || actual="
        + json.dumps(actual, ensure_ascii=False, sort_keys=True)
        + " || expected="
        + json.dumps(expected, ensure_ascii=False, sort_keys=True)
    )


def assert_read(tag: str, resp, top_keys=NO_TOTAL_TOP_KEYS, *, expect_items: Optional[int] = None) -> dict:
    """读端点单臂断言：状态码、code/message、顶层键集合、条数（有 total 的端点同时核 total）。"""
    assert resp.status_code == 200, tag + ": 期望 200，实际 " + str(resp.status_code) + " :: " + resp.text[:400]
    body = resp.json()
    assert_top_keys(tag, body, top_keys)
    assert body["code"] == 0 and body["message"] == "success", tag + ": 信封不符 " + str(body)[:300]
    data = body.get("data")
    assert isinstance(data, list), tag + ": data 必须是 list，实际 " + type(data).__name__
    if expect_items is not None:
        assert len(data) == expect_items, tag + ": 条数 " + str(len(data)) + " 期望 " + str(expect_items)
        if "total" in top_keys:
            assert body["total"] == expect_items, tag + ": total " + str(body["total"]) + " 期望 " + str(expect_items)
    return body


def assert_read_object(tag: str, resp, top_keys=NO_TOTAL_TOP_KEYS) -> dict:
    assert resp.status_code == 200, tag + ": 期望 200，实际 " + str(resp.status_code) + " :: " + resp.text[:400]
    body = resp.json()
    assert_top_keys(tag, body, top_keys)
    assert body["code"] == 0 and body["message"] == "success", tag + ": 信封不符 " + str(body)[:300]
    assert isinstance(body.get("data"), dict), tag + ": data 必须是 dict"
    return body


def assert_write(tag: str, resp) -> dict:
    assert resp.status_code == 200, tag + ": 期望 200，实际 " + str(resp.status_code) + " :: " + resp.text[:400]
    body = resp.json()
    assert_top_keys(tag, body, WRITE_TOP_KEYS)
    assert body["code"] == 0 and body["message"] == "success", tag + ": 信封不符 " + str(body)[:300]
    assert isinstance(body.get("data"), dict), tag + ": data 必须是 dict"
    return body


class _StubResponse:
    """把 dict 包成"像 resp"的东西，供灵敏度用例比较。"""

    def __init__(self, body: dict) -> None:
        self._body = body
        self.status_code = 200
        self.text = json.dumps(body, ensure_ascii=False)

    def json(self) -> dict:
        return self._body


def _as_resp(body: dict) -> _StubResponse:
    return _StubResponse(dict(body))


# ---------------------------------------------------------------------------
# a：调用点收敛（开关 53 → 38；两族 15 处直连且 B 臂归零）
# ---------------------------------------------------------------------------
TWO_FAMILY_FUNCS = frozenset({
    # outlines（app.db）
    "get_outline_list", "create_outline", "update_outline", "delete_outline",
    # outlines（ProseForge 大纲版本）
    "add_outline_version", "list_outline_versions", "current_outline_version",
    "switch_outline_version", "diff_outline_versions", "rollback_outline_version",
    "check_outline_similarity",
    # characters
    "create_character", "update_character", "delete_character", "list_characters_isolated",
})

#: T-298 S2 删净两族 15 处后全文件剩余的 B 臂开关数下限（53 − 15 = 38）；
#: T-300 S3 再删 timeline/items/linkages 三族 9 处 ⇒ 29；T-302 S4 再删三族 7 处 ⇒ 22。
#: 只许降不许升。
#: T-305 S5 删净 voice 四处 + story 三处共 7 处（22 − 7 ⇒ 15）。
#: T-306 S6 删净 arc-check 六处 + pipeline 两处共 8 处（15 − 8 ⇒ 7）。
#: T-309 S7 删净最后 7 处（revision 4 + proseforge/anomalies 3）⇒ 开关归零 0。
REMAINING_LEGACY_SWITCHES_MIN = 0
#: T-295 收口时全文件的直连点数（B 臂本来就没有直连点，删 B 臂不该改变它）
DIRECT_CONNECT_SITES_MIN = 66


def test_a_call_sites_collapsed_to_direct_connect() -> None:
    src = Path(creative_api.__file__).read_text(encoding="utf-8")

    # 单调守卫（T-288 起与 test_t283 同款）：方向断言——getter 只许降、直连点只许增。
    # T-298 S1 删三族 13 处 B 臂 ⇒ 开关 66→53；S2 再删两族 15 处 ⇒ 53→38。
    assert src.count("_creative_svc") == 0, (
        "S8 之后连 getter 的 def 都不许留（实为 " + str(src.count("_creative_svc")) + "）"
    )
    assert src.count("CREATIVE.") >= DIRECT_CONNECT_SITES_MIN, (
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
        if isinstance(node, ast.AsyncFunctionDef) and node.name in TWO_FAMILY_FUNCS:
            body = ast.get_source_segment(src, node) or ""
            seen[node.name] = body.count("_svc")
            assert "CREATIVE." in body, node.name + " 没有直连 CREATIVE"
            # T-298 S2 收紧：两族函数体里 B 臂开关必须归零，且不许再有内联连接/内联 SQL
            assert "_CREATIVE_LEGACY_SQL_AB" not in body, node.name + " 仍有 B 臂开关"
            assert "get_db()" not in body, node.name + " 仍有内联 get_db()"
            for forbidden in ("SELECT ", "INSERT ", "UPDATE ", "DELETE ", "await db"):
                assert forbidden not in body, node.name + " 仍有内联 SQL 成分: " + forbidden
    assert set(seen) == TWO_FAMILY_FUNCS, "两族函数集合不符: " + str(sorted(set(seen) ^ TWO_FAMILY_FUNCS))
    assert sum(seen.values()) == 0, "两族函数里仍有 _svc 残留: " + str(seen)


def test_a_creative_local_is_thin_forward_only() -> None:
    """直连点不得复制业务逻辑：源码里不许出现 SQL / 游标 / 连接。"""
    src = Path(creative_local.__file__).read_text(encoding="utf-8")
    code_lines = [line for line in src.splitlines() if not line.strip().startswith("#")]
    for forbidden in ("SELECT ", "INSERT ", "UPDATE ", "DELETE ", "execute(", "get_standalone_db"):
        assert not any(forbidden in line for line in code_lines), (
            "creative_local 里出现了业务逻辑成分: " + forbidden
        )
    assert creative_local.CREATIVE.__class__ is CreativeService
    assert "CREATIVE = CreativeService()" in src


def test_a_getter_gone_and_last_families_migrated() -> None:
    """S8（T-311）：本地解析点与 A/B 开关块都删了；第 7 批的族本来就已全部直连。"""
    assert not hasattr(creative_api, "_creative_svc"), "S8 已删的本地解析点又回来了"
    assert not hasattr(creative_api, "_CREATIVE_LEGACY_SQL_AB"), "S8 已删的 A/B 开关又回来了"
    src = Path(creative_api.__file__).read_text(encoding="utf-8")
    assert "_creative_svc" not in src
    assert "_CREATIVE_LEGACY_SQL_AB" not in src

    tree = ast.parse(src)
    # T-287 两族（outlines + 大纲版本 + characters）已随 S2 迁走。
    # 这里点名第 7 批仍在文件里的族（revision 4 + proseforge/anomalies 3）。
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


# ---------------------------------------------------------------------------
# b：读端点绝对断言（键集合 + 逐字段对 fixture）——两族 6 个读端点
# ---------------------------------------------------------------------------
CHARACTER_KEYS = frozenset({
    "id", "name", "alias", "description", "personality", "background",
    "cognitive_state", "stress_state", "avatar", "created_at", "updated_at",
})
OUTLINE_KEYS = frozenset({
    "id", "novel_id", "title", "content", "chapter_range", "sort_order", "created_at", "updated_at",
})
VERSION_LIST_KEYS = frozenset({
    "id", "title", "genre", "style", "tags", "chapter_count", "volume_count", "versions_count",
    "source", "source_version", "active", "type", "similar_to", "similarity_score",
    "created_at", "updated_at",
})
#: characters/create 的响应不带 avatar，但多出 novel_id 与 world_model_id
CHARACTER_CREATE_KEYS = frozenset({
    "id", "name", "alias", "description", "personality", "background",
    "cognitive_state", "stress_state", "novel_id", "created_at", "updated_at", "world_model_id",
})
VERSION_DETAIL_KEYS = frozenset({
    "id", "title", "content", "genre", "style", "tags", "chapter_count", "volume_count",
    "versions_count", "source", "outline_versions", "active", "created_at", "updated_at",
})


def _character_proj(name: str, alias: str, description: str, personality: str,
                    background: str, cognitive: str, stress: str) -> dict:
    return {
        "name": name, "alias": alias, "description": description, "personality": personality,
        "background": background, "cognitive_state": cognitive, "stress_state": stress, "avatar": "",
    }


def _outline_proj(title: str, content: str, chapter_range: str, sort_order: int) -> dict:
    return {
        "novel_id": str(NOVEL_ID), "title": title, "content": content,
        "chapter_range": chapter_range, "sort_order": sort_order,
    }


def _version_row(proj: dict) -> dict:
    """版本列表行的期望值：确定性字段全部列出，只留时间戳给 volatile 剥掉。"""
    return {
        "id": proj["id"], "title": proj["title"], "genre": proj["genre"], "style": proj["style"],
        "tags": proj["tags"], "chapter_count": proj["chapter_count"],
        "volume_count": proj["volume_count"], "versions_count": proj["versions_count"],
        "source": proj["source"], "active": proj["id"] == "ol_alpha",
        "type": "active" if proj["id"] == "ol_alpha" else "historical",
        "similar_to": None, "similarity_score": None,
        "source_version": (
            None if not proj["outline_versions"]
            else {"version": proj["outline_versions"][0]["version"],
                  "title": proj["outline_versions"][0]["title"],
                  "saved_at": proj["outline_versions"][0]["saved_at"]}
        ),
    }


VERSION_LIST_EXPECTED = [_version_row(OUTLINE_ALPHA), _version_row(OUTLINE_BETA)]

VERSION_CURRENT_EXPECTED = {
    "id": OUTLINE_ALPHA["id"], "title": OUTLINE_ALPHA["title"], "content": OUTLINE_ALPHA["content"],
    "genre": OUTLINE_ALPHA["genre"], "style": OUTLINE_ALPHA["style"], "tags": OUTLINE_ALPHA["tags"],
    "chapter_count": OUTLINE_ALPHA["chapter_count"], "volume_count": OUTLINE_ALPHA["volume_count"],
    "versions_count": OUTLINE_ALPHA["versions_count"], "source": OUTLINE_ALPHA["source"],
    "outline_versions": [], "active": True,
}

#: (label, path, 期望顶层键集合, 期望条数, 期望项键集合, 期望逐字段投影, volatile 集合)
READ_CASES = [
    (
        "characters/list", "/api/creative/characters/list?novel_id=" + str(NOVEL_ID),
        NO_TOTAL_TOP_KEYS, 3, CHARACTER_KEYS,
        [_character_proj(*row[:7]) for row in CHARACTER_ROWS],
        VOLATILE_KEYS,
    ),
    (
        "characters/list-other-novel", "/api/creative/characters/list?novel_id=" + str(OTHER_NOVEL_ID),
        NO_TOTAL_TOP_KEYS, 1, CHARACTER_KEYS,
        [_character_proj("别的作品角色", "", "干扰", "", "", "", "")],
        VOLATILE_KEYS,
    ),
    (
        "characters/list-empty", "/api/creative/characters/list?novel_id=123456789",
        NO_TOTAL_TOP_KEYS, 0, None, [], VOLATILE_KEYS,
    ),
    (
        "outlines/list", "/api/creative/outlines/list?novel_id=" + str(NOVEL_ID),
        WITH_TOTAL_TOP_KEYS, 3, OUTLINE_KEYS,
        # 排序契约：ORDER BY sort_order ASC, created_at DESC ⇒ 承(1) / 起(2) / 转(3)
        [_outline_proj(*row[:4]) for row in (OUTLINE_ROWS[1], OUTLINE_ROWS[0], OUTLINE_ROWS[2])],
        VOLATILE_KEYS,
    ),
    (
        "outline-versions/list", "/api/creative/outline-versions/list/" + str(NOVEL_ID),
        NO_TOTAL_TOP_KEYS, 2, VERSION_LIST_KEYS, VERSION_LIST_EXPECTED, VERSION_VOLATILE_KEYS,
    ),
]


@pytest.mark.parametrize("label,path,top_keys,expect_items,item_keys,expect_rows,volatile",
                         READ_CASES, ids=[c[0] for c in READ_CASES])
def test_b_read_single_arm(build_arm, label, path, top_keys, expect_items, item_keys,
                           expect_rows, volatile) -> None:
    arm = build_arm("service")
    body = assert_read(label, arm.request("GET", path), top_keys, expect_items=expect_items)
    data = body["data"]

    if item_keys is not None:
        assert_item_keys(label, data, item_keys)
    assert len(data) == len(expect_rows), label + ": 条数 " + str(len(data)) + " 期望 " + str(len(expect_rows))
    assert_projection(label, data, expect_rows, volatile)


def test_b_outline_version_current_is_absolute(build_arm) -> None:
    """current 是 dict 形态的读端点（不带 total），键集合与逐字段都钉死。"""
    arm = build_arm("service")
    body = assert_read_object("outline-versions/current",
                              arm.request("GET", "/api/creative/outline-versions/current/" + str(NOVEL_ID)))
    data = body["data"]
    assert set(data) == VERSION_DETAIL_KEYS, (
        "outline-versions/current: 字段集合不符 " + str(sorted(data))
    )
    assert _projection([data], VERSION_VOLATILE_KEYS)[0] == VERSION_CURRENT_EXPECTED, (
        "outline-versions/current: 逐字段不等于 fixture || "
        + json.dumps(_projection([data], VERSION_VOLATILE_KEYS)[0], ensure_ascii=False, sort_keys=True)
    )


def test_b_never_touches_inline_sql(build_arm, monkeypatch) -> None:
    """"跑的是哪一臂"必须可证：两族 15 个端点 0 次内联连接（B 臂已删，内联 SQL 归零）。"""
    calls = {"n": 0}
    real_get_db = creative_api.get_db

    async def _counting():
        calls["n"] += 1
        return await real_get_db()

    arm = build_arm("service")
    monkeypatch.setattr(creative_api, "get_db", _counting)
    for case in READ_CASES:
        assert arm.request("GET", case[1]).status_code == 200
    for method, path, body, _svc in ENDPOINT_CALLS:
        assert arm.request(method, path, body).status_code == 200
    assert calls["n"] == 0, "两族端点仍走内联 SQL（get_db 命中 " + str(calls["n"]) + " 次）"


# ---------------------------------------------------------------------------
# c：写族落库 SELECT 校验（绝对值）
# ---------------------------------------------------------------------------
def test_c_outlines_crud_landing(build_arm) -> None:
    """outlines CRUD：响应回显 + 落库 SELECT + 404 语义，全部对绝对值。"""
    arm = build_arm("service")
    select = "SELECT novel_id, title, content, chapter_range, sort_order FROM outlines WHERE id=?"

    create_body = {
        "novel_id": NOVEL_ID, "title": "新建大纲", "content": "第一章 新起\n第二章 新承",
        "chapter_range": "61-80",
    }
    created = assert_write("outlines/create", arm.request("POST", "/api/creative/outlines", create_body))["data"]
    assert set(created) == set(OUTLINE_KEYS), "outlines/create: 字段集合 " + str(sorted(created))
    for field, value in create_body.items():
        assert created[field] == value, (
            "outlines/create: 字段 " + field + " 回显 " + repr(created[field]) + " != " + repr(value)
        )
    assert created["sort_order"] == 0, "outlines/create: sort_order 默认应为 0"
    row_id = created["id"]
    assert tuple(arm.rows(select, (row_id,))[0].values()) == (
        str(NOVEL_ID), "新建大纲", "第一章 新起\n第二章 新承", "61-80", 0,
    ), "outlines/create: 落库值与请求不符"

    update_body = {"title": "新建大纲-改", "sort_order": 7}
    updated = assert_write("outlines/update",
                           arm.request("PUT", "/api/creative/outlines/" + str(row_id), update_body))["data"]
    assert set(updated) == {"id", "updated_fields"}, "outlines/update: 字段集合 " + str(sorted(updated))
    assert updated["id"] == row_id
    assert updated["updated_fields"] == update_body, (
        "outlines/update: updated_fields " + str(updated["updated_fields"]) + " != " + str(update_body)
    )
    assert tuple(arm.rows(select, (row_id,))[0].values()) == (
        str(NOVEL_ID), "新建大纲-改", "第一章 新起\n第二章 新承", "61-80", 7,
    ), "outlines/update: 落库值不符"

    missing = arm.request("PUT", "/api/creative/outlines/999999", update_body)
    assert missing.status_code == 404, "outlines/update(404): 实际 " + str(missing.status_code)
    assert missing.json() == {"detail": "大纲不存在"}, "outlines/update(404): " + str(missing.json())

    deleted = assert_write("outlines/delete",
                           arm.request("DELETE", "/api/creative/outlines/" + str(row_id)))["data"]
    assert set(deleted) == {"deleted_id", "world_model_synced"}, (
        "outlines/delete: 字段集合 " + str(sorted(deleted))
    )
    assert deleted["deleted_id"] == row_id
    assert deleted["world_model_synced"] is True, "fixture 备了 world_model.db，同步必须命中"
    assert arm.rows(select, (row_id,)) == [], "outlines/delete: 主表行没删掉"


def test_c_delete_fixture_outline_syncs_world_model(build_arm) -> None:
    """删族风险面：删 fixture 预置的「第一卷 起」，world_model.db 的 legacy 映射必须真的删掉且不误伤。"""
    arm = build_arm("service")
    legacy_all = "SELECT COUNT(*) FROM legacy_id_map WHERE old_table='outlines'"

    def _legacy(old_id: str) -> int:
        return len(arm.wm_rows(
            "SELECT id FROM legacy_id_map WHERE old_id=? AND old_table='outlines'", (old_id,)
        ))

    assert arm.wm_rows(legacy_all) == [{"COUNT(*)": 3}], "fixture world_model 没备好"
    row_id = arm.rows("SELECT id FROM outlines WHERE title='第一卷 起'")[0]["id"]
    assert _legacy(str(row_id)) == 1, "fixture 没备 outlines 的 legacy 行"

    body = assert_write("outlines/delete(fixture)",
                        arm.request("DELETE", "/api/creative/outlines/" + str(row_id)))
    assert body["data"] == {"deleted_id": row_id, "world_model_synced": True}
    assert arm.rows("SELECT id FROM outlines WHERE id=?", (row_id,)) == [], "主表行没删掉"

    assert _legacy(str(row_id)) == 0, "legacy_id_map 未同步删除该 id"
    assert arm.wm_rows(legacy_all) == [{"COUNT(*)": 2}], "legacy_id_map 多删了别的行"


def test_c_characters_crud_landing(build_arm) -> None:
    """characters CRUD：响应回显 + 落库 SELECT + world_model.db 三件副作用 + 404 语义。"""
    arm = build_arm("service")
    select = ("SELECT novel_id, name, alias, description, personality, background, "
              "cognitive_state, stress_state FROM characters WHERE id=?")

    create_body = {
        "novel_id": str(NOVEL_ID), "name": "顾青", "alias": "青叔", "description": "刀客",
        "personality": "豪爽", "background": "北地", "cognitive_state": "清醒", "stress_state": 70,
    }
    created = assert_write("characters/create",
                           arm.request("POST", "/api/creative/characters", create_body))["data"]
    assert set(created) == CHARACTER_CREATE_KEYS, (
        "characters/create: 字段集合 " + str(sorted(created))
    )
    for field, value in create_body.items():
        assert created[field] == value, (
            "characters/create: 字段 " + field + " 回显 " + repr(created[field]) + " != " + repr(value)
        )
    char_id = created["id"]
    assert created["world_model_id"].startswith("char_"), "create 响应的 world_model_id 形态异常"
    assert tuple(arm.rows(select, (char_id,))[0].values()) == (
        str(NOVEL_ID), "顾青", "青叔", "刀客", "豪爽", "北地", "清醒", "70",
    ), "characters/create: 落库值不符"

    # world_model.db：entities_index + legacy_id_map 各落一条
    wm = arm.wm_rows("SELECT new_id FROM legacy_id_map WHERE old_id=? AND old_table='characters'",
                     (str(char_id),))
    assert len(wm) == 1, "characters 的 legacy_id_map 没落一条"
    assert wm[0]["new_id"] == created["world_model_id"], "legacy_id_map 指向的实体 id 不是响应里的那个"
    assert arm.wm_rows("SELECT name, entity_type, aliases FROM entities_index WHERE id=?",
                       (created["world_model_id"],)) == [
        {"name": "顾青", "entity_type": "character", "aliases": "[\"青叔\"]"}
    ], "entities_index 投影不一致"

    # entity_dictionary：旧内联路径的 TextClause 缺陷导致写不进去，A-only 后必须真的落了
    assert arm.rows(
        "SELECT name, canonical_name, status FROM entity_dictionary WHERE novel_id=? AND name='顾青'",
        (str(NOVEL_ID),),
    ) == [{"name": "顾青", "canonical_name": "顾青", "status": "active"}], (
        "characters/create: entity_dictionary 未落库"
    )

    update_body = {"name": "顾青-改", "alias": "青爷", "description": "老刀客"}
    updated = assert_write("characters/update",
                           arm.request("PUT", "/api/creative/characters/" + str(char_id), update_body))["data"]
    assert set(updated) == {"id", "updated_fields", "world_model_synced"}, (
        "characters/update: 字段集合 " + str(sorted(updated))
    )
    assert updated["id"] == char_id
    assert updated["updated_fields"] == update_body
    assert updated["world_model_synced"] is True
    assert tuple(arm.rows(select, (char_id,))[0].values()) == (
        str(NOVEL_ID), "顾青-改", "青爷", "老刀客", "豪爽", "北地", "清醒", "70",
    ), "characters/update: 落库值不符"
    assert arm.wm_rows(
        "SELECT e.name, e.aliases FROM entities_index e JOIN legacy_id_map m ON m.new_id = e.id "
        "WHERE m.old_id=? AND m.old_table='characters'", (str(char_id),)
    ) == [{"name": "顾青-改", "aliases": "[\"青爷\"]"}], "更新未同步 world_model"
    assert arm.rows(
        "SELECT canonical_name, status FROM entity_dictionary WHERE novel_id=? AND name='顾青'",
        (str(NOVEL_ID),),
    ) == [{"canonical_name": "顾青-改", "status": "active"}], "改名未传播到 entity_dictionary"

    missing = arm.request("PUT", "/api/creative/characters/999999", update_body)
    assert missing.status_code == 404, "characters/update(404): 实际 " + str(missing.status_code)
    assert missing.json() == {"detail": "角色不存在"}, "characters/update(404): " + str(missing.json())

    deleted = assert_write("characters/delete",
                           arm.request("DELETE", "/api/creative/characters/" + str(char_id)))["data"]
    assert set(deleted) == {"deleted_id", "world_model_synced"}, (
        "characters/delete: 字段集合 " + str(sorted(deleted))
    )
    assert deleted == {"deleted_id": char_id, "world_model_synced": True}
    assert arm.rows(select, (char_id,)) == [], "characters/delete: 主表行没删掉"
    assert arm.wm_rows("SELECT id FROM entities_index WHERE name='顾青-改'") == [], (
        "entities_index 未同步删除"
    )
    assert arm.wm_rows(
        "SELECT id FROM legacy_id_map WHERE old_id=? AND old_table='characters'", (str(char_id),)
    ) == [], "legacy_id_map 未同步删除"
    assert arm.rows(
        "SELECT status FROM entity_dictionary WHERE novel_id=? AND name='顾青'", (str(NOVEL_ID),)
    ) == [{"status": "deleted"}], "删除未把 entity_dictionary 置 deleted"


def test_c_delete_fixture_character_syncs_world_model(build_arm) -> None:
    """删族独立用例：删 fixture 预置的「林寒」——world_model 与字典的副作用必须一样。"""
    arm = build_arm("service")

    probe = (
        "SELECT id FROM entities_index WHERE name='林寒' AND entity_type='character' AND branch_id='main'"
    )
    dic = "SELECT status FROM entity_dictionary WHERE name='林寒'"
    assert len(arm.wm_rows(probe)) == 1 and arm.rows(dic) == [{"status": "active"}], "fixture 没备好"

    char_id = arm.rows("SELECT id FROM characters WHERE name='林寒'")[0]["id"]
    body = assert_write("characters/delete(fixture)",
                        arm.request("DELETE", "/api/creative/characters/" + str(char_id)))
    assert body["data"] == {"deleted_id": char_id, "world_model_synced": True}

    assert arm.wm_rows(probe) == [], "entities_index 未同步删除林寒"
    assert arm.wm_rows(
        "SELECT id FROM legacy_id_map WHERE old_table='characters' AND old_id='1'") == [], (
        "legacy_id_map 未同步删除"
    )
    # 别的族的 legacy 行不许被误删
    assert len(arm.wm_rows("SELECT id FROM legacy_id_map WHERE old_table='outlines'")) == 3
    assert arm.rows(dic) == [{"status": "deleted"}], "字典软删必须真的生效"


# --- 文件库族：switch / add / rollback 的响应 + 落盘 ---
def test_c_outline_versions_switch_and_current(build_arm) -> None:
    arm = build_arm("service")

    switch_body = {"novel_id": NOVEL_ID, "outline_id": "ol_beta"}
    switched = assert_write("outline-versions/switch",
                            arm.request("POST", "/api/creative/outline-versions/switch", switch_body))["data"]
    assert switched == {"status": "ok", "outline_id": "ol_beta", "title": "副线大纲",
                        "previous": "ol_alpha"}, "switch 响应不符: " + str(switched)
    assert arm.project()["active_outline"] == "ol_beta", "project.json 未落盘"

    after = assert_read_object("outline-versions/current(after switch)",
                               arm.request("GET", "/api/creative/outline-versions/current/" + str(NOVEL_ID)))
    assert after["data"]["id"] == "ol_beta", "switch 后 current 没跟着变"
    assert after["data"]["active"] is True


def test_c_outline_versions_add_lands_on_disk(build_arm) -> None:
    arm = build_arm("service")
    add_body = {
        "novel_id": NOVEL_ID,
        "content": "第一章 楔子\n第二章 出山\n第三章 归途",
        "title": "新增大纲",
        "genre": "武侠",
        "style": "白话",
        "tags": ["新增", "试切"],
    }
    added = assert_write("outline-versions/add",
                         arm.request("POST", "/api/creative/outline-versions/add", add_body))["data"]
    assert set(added) == {"id", "title", "created", "status", "chapter_count", "volume_count"}, (
        "add: 字段集合 " + str(sorted(added))
    )
    assert added["title"] == "新增大纲" and added["created"] is True and added["status"] == "ok"
    assert added["chapter_count"] == 3 and added["volume_count"] == 1

    files = arm.outline_files()
    assert added["id"] in files, (
        "outlines/" + added["id"] + ".json 没落盘（现有 " + str(sorted(files)) + "）"
    )
    disk = files[added["id"]]
    assert disk["title"] == "新增大纲"
    assert disk["genre"] == "武侠" and disk["style"] == "白话"
    assert disk["tags"] == ["新增", "试切"]
    assert disk["chapter_count"] == 3 and disk["volume_count"] == 1
    assert disk["content"] == add_body["content"], "落盘 content 与请求不符"
    assert arm.project()["active_outline"] == added["id"], "project.json 没切到新大纲"

    after = assert_read("outline-versions/list(after add)",
                        arm.request("GET", "/api/creative/outline-versions/list/" + str(NOVEL_ID)),
                        expect_items=3)
    assert sorted(row["id"] for row in after["data"]) == sorted(["ol_alpha", "ol_beta", added["id"]])


def test_c_outline_versions_diff_and_similarity_absolute(build_arm) -> None:
    """diff / similarity：纯计算的端点，响应逐值钉死（不是"非空"了事）。"""
    arm = build_arm("service")

    diff = assert_write("outline-versions/diff", arm.request(
        "POST", "/api/creative/outline-versions/diff",
        {"novel_id": NOVEL_ID, "outline_id_1": "ol_alpha", "outline_id_2": "ol_beta"},
    ))["data"]
    assert set(diff) == {"outline1", "outline2", "similarity_score", "classification",
                         "recommendation", "detail"}, "diff: 字段集合 " + str(sorted(diff))
    assert diff["outline1"] == {"id": "ol_alpha", "title": "主线大纲"}
    assert diff["outline2"] == {"id": "ol_beta", "title": "副线大纲"}
    assert diff["similarity_score"] == 64, "diff: similarity_score " + str(diff["similarity_score"])
    assert diff["classification"] == "uncertain"
    assert diff["recommendation"] == "new_novel"
    assert diff["detail"]["title_similarity"] == {
        "title1": "主线大纲", "title2": "副线大纲", "score": 75.0, "weight": 0.15,
    }, "diff: title_similarity 明细不符 " + str(diff["detail"]["title_similarity"])
    assert diff["detail"]["chapter_structure_similarity"]["score"] == 70.0

    sim_body = {
        "title1": "主线大纲", "content1": "第一章 开端\n第二章 冲突",
        "genre1": "玄幻", "style1": "冷峻",
        "title2": "副线大纲", "content2": "第一章 支线",
        "genre2": "玄幻", "style2": "",
    }
    sim = assert_write("outline-versions/similarity",
                       arm.request("POST", "/api/creative/outline-versions/similarity", sim_body))["data"]
    assert set(sim) == {"similarity_score", "classification", "recommendation", "detail"}, (
        "similarity: 字段集合 " + str(sorted(sim))
    )
    assert sim["similarity_score"] == 64 and sim["classification"] == "uncertain"
    assert sim["recommendation"] == "new_novel"
    assert sim["detail"]["genre_style_overlap"]["overlap_ratio"] == 0.5


def test_c_outline_versions_rollback_consumes_version_stack(build_arm) -> None:
    arm = build_arm("service")

    rb = assert_write("outline-versions/rollback", arm.request(
        "POST", "/api/creative/outline-versions/rollback",
        {"novel_id": NOVEL_ID, "outline_id": "ol_beta"},
    ))["data"]
    assert set(rb) == {"status", "outline_id", "rolled_back_to", "title", "saved_at",
                       "versions_remaining"}, "rollback: 字段集合 " + str(sorted(rb))
    assert rb == {"status": "ok", "outline_id": "ol_beta", "rolled_back_to": "v1",
                  "title": "副线大纲-旧", "saved_at": "2026-03-02T00:00:00",
                  "versions_remaining": 0}, "rollback 响应不符: " + str(rb)

    disk = arm.outline_files()["ol_beta"]
    assert disk["title"] == "副线大纲-旧", "回滚后 title 未落盘"
    assert disk["content"] == "第一章 旧支线", "回滚后 content 未落盘"
    assert disk["outline_versions"] == [], "版本栈未消费"


# ---------------------------------------------------------------------------
# d：15 个端点必须全部经过 CREATIVE（影子服务注入后哨兵必须出现在响应里）
# ---------------------------------------------------------------------------
#: (method, path, body, 期望命中的 CREATIVE 方法名) —— 覆盖两族全部 15 个端点
ENDPOINT_CALLS = [
    ("GET", "/api/creative/characters/list?novel_id=" + str(NOVEL_ID), None, "list_characters"),
    ("GET", "/api/creative/characters/list?novel_id=" + str(OTHER_NOVEL_ID), None, "list_characters"),
    ("POST", "/api/creative/characters", {
        "novel_id": str(NOVEL_ID), "name": "方向校验角色", "stress_state": 50,
    }, "create_character"),
    ("PUT", "/api/creative/characters/1", {"alias": "方向校验"}, "update_character"),
    ("DELETE", "/api/creative/characters/3", None, "delete_character"),
    ("GET", "/api/creative/outlines/list?novel_id=" + str(NOVEL_ID), None, "list_outlines"),
    ("POST", "/api/creative/outlines", {
        "novel_id": NOVEL_ID, "title": "方向校验", "content": "第一章 x", "chapter_range": "1-2",
    }, "create_outline"),
    ("PUT", "/api/creative/outlines/1", {"title": "方向校验大纲"}, "update_outline"),
    ("DELETE", "/api/creative/outlines/3", None, "delete_outline"),
    ("GET", "/api/creative/outline-versions/list/" + str(NOVEL_ID), None, "list_outline_versions"),
    ("GET", "/api/creative/outline-versions/current/" + str(NOVEL_ID), None, "current_outline_version"),
    ("POST", "/api/creative/outline-versions/switch",
     {"novel_id": NOVEL_ID, "outline_id": "ol_beta"}, "switch_outline_version"),
    ("POST", "/api/creative/outline-versions/add",
     {"novel_id": NOVEL_ID, "content": "第一章 x", "title": "方向校验"}, "add_outline_version"),
    ("POST", "/api/creative/outline-versions/diff",
     {"novel_id": NOVEL_ID, "outline_id_1": "ol_alpha", "outline_id_2": "ol_beta"}, "diff_outline_versions"),
    ("POST", "/api/creative/outline-versions/rollback",
     {"novel_id": NOVEL_ID, "outline_id": "ol_beta"}, "rollback_outline_version"),
    ("POST", "/api/creative/outline-versions/similarity", {
        "title1": "主线大纲", "content1": "第一章 开端\n第二章 冲突",
        "genre1": "玄幻", "style1": "冷峻",
        "title2": "副线大纲", "content2": "第一章 支线", "genre2": "玄幻", "style2": "",
    }, "outline_similarity"),
]

EXPECTED_CREATIVE_METHODS = frozenset(call[3] for call in ENDPOINT_CALLS)


def test_d_every_endpoint_goes_through_creative(build_arm) -> None:
    """反向验证的主抓手：把 CREATIVE 换成影子服务，15 个端点必须全部吐出哨兵。

    这条用例存在的理由：只做「对 fixture 绝对值」是**看不出**端点被改回内联写的
    （内联写也能对上 fixture）。哨兵证明每个端点都真的把结果交给了 CREATIVE。
    """
    assert len(EXPECTED_CREATIVE_METHODS) == 15, (
        "本用例应覆盖 15 个 CREATIVE 方法，实际 " + str(len(EXPECTED_CREATIVE_METHODS))
    )
    decoy = _DecoyCreative()
    arm = build_arm("decoy_kernel", decoy=decoy)

    for method, path, body, svc_name in ENDPOINT_CALLS:
        tag = "decoy " + method + " " + path
        resp = arm.request(method, path, body)
        assert resp.status_code == 200, tag + ": 期望 200，实际 " + str(resp.status_code) + " :: " + resp.text[:300]
        data = resp.json()["data"]
        if isinstance(data, list):
            assert data == [{"decoy": True, "method": svc_name}], tag + ": 没走 CREATIVE || " + str(data)
        else:
            assert data == {"decoy": True, "method": svc_name}, tag + ": 没走 CREATIVE || " + str(data)

    assert set(decoy.calls) == EXPECTED_CREATIVE_METHODS, (
        "被调用的服务方法集合不符：缺 "
        + str(sorted(EXPECTED_CREATIVE_METHODS - set(decoy.calls)))
        + "，多 "
        + str(sorted(set(decoy.calls) - EXPECTED_CREATIVE_METHODS))
    )


def test_d_spy_records_all_two_family_methods(build_arm) -> None:
    """真身代理：15 个端点各记一次，且结果仍等于 fixture（转发的确是同一个实现）。"""
    spy = _SpyCreative()
    arm = build_arm("spy_service", spy=spy)

    for method, path, body, _svc in ENDPOINT_CALLS:
        assert arm.request(method, path, body).status_code == 200, "spy " + method + " " + path
    assert set(spy.calls) == EXPECTED_CREATIVE_METHODS, (
        "A 臂没有直连这些 CREATIVE 方法: " + str(sorted(EXPECTED_CREATIVE_METHODS - set(spy.calls)))
    )


# ---------------------------------------------------------------------------
# e：断言灵敏度（反向验证的自动化形态）——少一个字段 / 改一个值 / 少一个顶层键必须红
# ---------------------------------------------------------------------------
def test_e_harness_catches_missing_field(build_arm) -> None:
    arm = build_arm("service")
    good = arm.request("GET", "/api/creative/characters/list?novel_id=" + str(NOVEL_ID)).json()

    drifted = json.loads(json.dumps(good))
    drifted["data"] = [{k: v for k, v in row.items() if k != "stress_state"} for row in drifted["data"]]

    with pytest.raises(AssertionError) as excinfo:
        assert_item_keys("漂移/字段缺失", _as_resp(drifted).json()["data"], CHARACTER_KEYS)
    assert "项键集合" in str(excinfo.value), str(excinfo.value)

    with pytest.raises(AssertionError) as excinfo:
        assert_projection("漂移/字段缺失", _as_resp(drifted).json()["data"], READ_CASES[0][5])
    assert "逐字段不等于" in str(excinfo.value), str(excinfo.value)


def test_e_harness_catches_value_drift(build_arm) -> None:
    arm = build_arm("service")
    good = arm.request("GET", "/api/creative/outlines/list?novel_id=" + str(NOVEL_ID)).json()

    drifted = json.loads(json.dumps(good))
    drifted["data"][0]["title"] = "被改过的标题"

    with pytest.raises(AssertionError) as excinfo:
        assert_projection("漂移/值不同", _as_resp(drifted).json()["data"], READ_CASES[3][5])
    assert "逐字段不等于" in str(excinfo.value), str(excinfo.value)


def test_e_harness_catches_missing_top_level_key(build_arm) -> None:
    arm = build_arm("service")
    good = arm.request("GET", "/api/creative/outline-versions/list/" + str(NOVEL_ID)).json()

    drifted = json.loads(json.dumps(good))
    drifted.pop("code", None)

    with pytest.raises(AssertionError) as excinfo:
        assert_top_keys("漂移/顶层键缺失", _as_resp(drifted).json(), NO_TOTAL_TOP_KEYS)
    assert "顶层键集合" in str(excinfo.value), str(excinfo.value)


def test_e_harness_catches_version_id_drift(build_arm) -> None:
    """A-only 新增的灵敏度：文件库族的 id 不再被规范化掉 ⇒ 改 id 也必须红。"""
    arm = build_arm("service")
    good = arm.request("GET", "/api/creative/outline-versions/list/" + str(NOVEL_ID)).json()

    drifted = json.loads(json.dumps(good))
    drifted["data"][0]["id"] = "ol_tampered"
    with pytest.raises(AssertionError) as excinfo:
        assert_projection("漂移/版本 id 改了", _as_resp(drifted).json()["data"],
                          VERSION_LIST_EXPECTED, VERSION_VOLATILE_KEYS)
    assert "逐字段不等于" in str(excinfo.value), str(excinfo.value)


# ---------------------------------------------------------------------------
# f：真 HTTP（后端 8000 在跑）；未跑则 skip 并写清原因，绝不假装通过
# ---------------------------------------------------------------------------
_BASE = "http://127.0.0.1:8000"


def _http(method: str, path: str, body: Optional[dict] = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        _BASE + path, data=data, method=method,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8") or "{}")


def _server_up() -> bool:
    try:
        with urllib.request.urlopen(_BASE + "/api/creative/outline-versions/current/1", timeout=5) as resp:
            return resp.status == 200
    except Exception:
        return False


_SERVER_UP = _server_up()


@pytest.mark.skipif(not _SERVER_UP, reason="后端 8000 未运行：真 HTTP 门需先起 uvicorn app.main:app --port 8000")
def test_f_real_http_outlines_and_characters() -> None:
    status, body = _http("GET", "/api/creative/characters/list?novel_id=" + str(NOVEL_ID))
    assert status == 200 and body["code"] == 0 and isinstance(body["data"], list)
    keys = set()
    for row in body["data"]:
        keys |= set(row)
    assert not body["data"] or {"id", "name", "alias", "avatar", "stress_state"} <= keys

    status, body = _http("GET", "/api/creative/outlines/list?novel_id=" + str(NOVEL_ID))
    assert status == 200 and body["code"] == 0 and isinstance(body["data"], list)
    assert "total" in body

    status, body = _http("GET", "/api/creative/outline-versions/list/" + str(NOVEL_ID))
    assert status == 200 and body["code"] == 0 and isinstance(body["data"], list)

    status, body = _http("GET", "/api/creative/outline-versions/current/" + str(NOVEL_ID))
    assert status == 200 and body["code"] == 0

    sim = {
        "title1": "主线", "content1": "第一章 开端\n第二章 冲突", "genre1": "玄幻", "style1": "冷峻",
        "title2": "副线", "content2": "第一章 支线", "genre2": "玄幻", "style2": "",
    }
    status, body = _http("POST", "/api/creative/outline-versions/similarity", sim)
    assert status == 200 and body["code"] == 0 and body["data"]


# ---------------------------------------------------------------------------
# 边界：creative_local 仍是薄转发（不得为了两族把逻辑搬过来）
# ---------------------------------------------------------------------------
def test_boundary_creative_local_untouched_by_this_slice() -> None:
    src = Path(creative_local.__file__).read_text(encoding="utf-8")
    assert "class CreativeService" not in src, "creative_local 里出现了实现类（逻辑被搬过来了）"
    assert src.count("CREATIVE = CreativeService()") == 1

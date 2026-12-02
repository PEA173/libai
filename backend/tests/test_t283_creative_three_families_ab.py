"""T-283 / T-298（B5 收尾 S1）：creative 三族直连 CREATIVE 的 A-only 断言。

T-283 起本文件是 A/B **双臂对冲**（service 臂 vs 内联 SQL 的回退臂）。
T-298 S1 把三族 13 处 B 臂（内联 SQL 回退 + `if not _CREATIVE_LEGACY_SQL_AB:` 外壳）整段删净后，
本文件降级为 **A-only**：夹具只留服务臂，断言从「两臂相等」换成「与 fixture 绝对值相等」。

为什么强度没降（对照改造前后）
-----------------------------
- 改造前：① 顶层键集合 A==B；② data 项键集合 A==B；③ 逐字段 A==B（只规范化易变字段）；
  ④ 写族落库 SELECT；⑤ 删族 world_model.db 副作用；⑥ 对冲灵敏度 3 条。
  但 ②③ 的参照物是 B 臂自己 —— B 臂删掉后「两臂相等」是同一份代码的同义反复。
- 改造后：② 改成**显式期望键集合**（17/10 个字段一个不少）；③ 改成**对 fixture 输入值的绝对值断言**
  （覆盖全部非易变字段，不是抽样）；④⑤⑥ 逐条保留；并新增「该族函数体不得再出现
  `_CREATIVE_LEGACY_SQL_AB`」与「三族 0 次 get_db()」两道守卫。

门
--
a 调用点收敛（开关 66 → 38；三族 13 处直连且 B 臂归零）/
b 读端点绝对断言 / c 写族落库校验 / d 假内核不改结果 / e 断言灵敏度。
"""
from __future__ import annotations

import ast
import json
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

NOVEL_ID = 990283
OTHER_NOVEL_ID = 770283

#: 易变字段（每次请求必然不同，不可作绝对值断言）：只规范化这些，其余一律逐值相等
VOLATILE_KEYS = frozenset({
    "id", "created_at", "updated_at", "createdAt", "updatedAt", "deleted_at", "deletedAt",
})

#: 读端点顶层键集合（写族没有 total）
READ_TOP_KEYS = frozenset({"code", "message", "data", "total"})
WRITE_TOP_KEYS = frozenset({"code", "message", "data"})

APP_SCHEMA = """
CREATE TABLE memos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    content TEXT DEFAULT '',
    category TEXT DEFAULT 'general',
    is_pinned INTEGER DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    status TEXT DEFAULT 'active',
    deleted_at TIMESTAMP
);
CREATE TABLE world_settings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id INTEGER NOT NULL,
    category TEXT DEFAULT 'general',
    name TEXT NOT NULL,
    description TEXT DEFAULT '',
    rules TEXT DEFAULT '[]',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    map_type TEXT DEFAULT 'location', coords_2d TEXT DEFAULT '', coords_3d TEXT DEFAULT '',
    node_type TEXT DEFAULT '', parent_id INTEGER, coordinate_x REAL DEFAULT 0,
    coordinate_y REAL DEFAULT 0, status TEXT DEFAULT 'active', deleted_at TIMESTAMP
);
CREATE TABLE foreshadowings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    description TEXT DEFAULT '',
    plant_chapter TEXT DEFAULT '',
    resolve_chapter TEXT DEFAULT '',
    status TEXT DEFAULT 'planted',
    priority INTEGER DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    category TEXT DEFAULT 'mainline', recovery_level TEXT DEFAULT 'B',
    is_truth_file INTEGER DEFAULT 0, importance TEXT DEFAULT 'normal',
    is_revealed INTEGER DEFAULT 0, reveal_chapter TEXT DEFAULT '', deleted_at TIMESTAMP
);
"""

WORLD_MODEL_SCHEMA = """
CREATE TABLE entities_index (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT,
    name TEXT,
    entity_type TEXT,
    branch_id TEXT DEFAULT 'main'
);
CREATE TABLE legacy_id_map (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT,
    old_id TEXT,
    old_table TEXT,
    new_id TEXT
);
"""

#: 固定 fixture 数据（created_at 刻意与插入顺序错开，避免"碰巧"按 id 排出来）
MEMO_ROWS = [
    ("备忘-甲", "内容甲", "general", 1, "2026-01-01T00:00:01"),
    ("备忘-乙", "内容乙", "plot", 0, "2026-01-01T00:00:03"),
    ("备忘-丙", "内容丙", "general", 0, "2026-01-01T00:00:02"),
]
WORLD_ROWS = [
    ("地理", "苍梧山", "山势险峻", "[]", "2026-01-02T00:00:02"),
    ("势力", "听雪楼", "杀手组织", '["不接单"]', "2026-01-02T00:00:03"),
    ("规则", "灵气枯竭", "百年一枯", "[]", "2026-01-02T00:00:01"),
]
FORESHADOW_ROWS = [
    ("伏笔-甲", "断剑", "mainline", "B", 1, 1, "2026-01-03T00:00:02"),
    ("伏笔-乙", "玉佩", "character", "A", 2, 0, "2026-01-03T00:00:03"),
    ("伏笔-丙", "旧约", "worldview", "S", 3, 1, "2026-01-03T00:00:01"),
]

#: world_model.db 里每个族备一行实体 + 三条 legacy 映射（删族同步必须真的命中）
WM_ROWS = {
    "world_settings": ("苍梧山", "location"),
    "foreshadowings": ("断剑", "event"),
    "memos": ("备忘-甲", "event"),
}


def _build_app_db(db_path: Path) -> None:
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(APP_SCHEMA)
        for title, content, category, pinned, created in MEMO_ROWS:
            conn.execute(
                "INSERT INTO memos (novel_id, title, content, category, is_pinned, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (NOVEL_ID, title, content, category, pinned, created, created),
            )
        conn.execute(
            "INSERT INTO memos (novel_id, title, content, category, is_pinned, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (OTHER_NOVEL_ID, "别的作品备忘", "干扰", "general", 0, "2026-01-01T00:00:09", "2026-01-01T00:00:09"),
        )
        for category, name, description, rules, created in WORLD_ROWS:
            conn.execute(
                "INSERT INTO world_settings (novel_id, category, name, description, rules, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (NOVEL_ID, category, name, description, rules, created, created),
            )
        for title, description, category, recovery, priority, is_truth, created in FORESHADOW_ROWS:
            conn.execute(
                "INSERT INTO foreshadowings "
                "(novel_id, title, description, category, recovery_level, status, priority, "
                " is_truth_file, created_at, updated_at) VALUES (?,?,?,?,?,'planted',?,?,?,?)",
                (NOVEL_ID, title, description, category, recovery, priority, is_truth, created, created),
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
        for legacy_table, (name, entity_type) in WM_ROWS.items():
            conn.execute(
                "INSERT INTO entities_index (novel_id, name, entity_type, branch_id) VALUES (?,?,?,'main')",
                (str(NOVEL_ID), name, entity_type),
            )
            # legacy_id_map 按主表真实 id 备 3 条（删族同步用 str(row_id) 作 old_id）
            for old_id in ("1", "2", "3"):
                conn.execute(
                    "INSERT INTO legacy_id_map (novel_id, old_id, old_table, new_id) VALUES (?,?,?,NULL)",
                    (str(NOVEL_ID), old_id, legacy_table),
                )
        conn.commit()
    finally:
        conn.close()


class _DecoyCreative:
    """影子服务：任何调用都记下来并返回哨兵——它一旦被当真源，结果必然不等于 fixture。"""

    def __init__(self) -> None:
        self.calls: List[str] = []

    def __getattr__(self, name: str):
        async def _boom(*_args: Any, **_kwargs: Any):
            self.calls.append(name)
            return {"decoy": True, "method": name}

        return _boom


class _Arm:
    """一臂：独立 fixture 库 + 独立 TestClient + 一整套 patch（请求期进出）。"""

    def __init__(
        self,
        name: str,
        client: TestClient,
        db_path: Path,
        vaults_dir: Path,
        patches: List[tuple],
        mp,
    ) -> None:
        self.name = name
        self.client = client
        self.db_path = db_path
        self.vaults_dir = vaults_dir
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

    def wm_scalar(self, sql: str, params: tuple = ()) -> Any:
        conn = sqlite3.connect(self.vaults_dir / str(NOVEL_ID) / "world_model.db")
        try:
            row = conn.execute(sql, params).fetchone()
            return row[0] if row else None
        finally:
            conn.close()


@pytest.fixture
def build_arm(tmp_path, monkeypatch):
    """造一臂（只剩直连服务臂）；"唯一真源"用例把 CREATIVE 换成影子服务来验。"""
    counters: Dict[str, int] = {}

    def _build(arm: str) -> _Arm:
        counters[arm] = counters.get(arm, 0) + 1
        suffix = f"{arm}{counters[arm]}"
        db_path = tmp_path / f"app_{suffix}.db"
        _build_app_db(db_path)
        vaults_dir = tmp_path / f"vaults_{suffix}"
        vaults_dir.mkdir()
        _build_world_model(vaults_dir)

        patches: List[tuple] = [
            (paths, "DATABASE_PATH", db_path),
            (paths, "VAULTS_DIR", vaults_dir),
        ]
        # S8（T-311）：本地解析点已删除 —— 影子服务再无从注入，这里把这一点钉死。
        assert not hasattr(creative_api, "_creative_svc"), (
            "S8 之后本地解析点必须不存在（影子服务无从注入）"
        )

        app = FastAPI()
        app.include_router(creative_api.router, prefix="/api")
        return _Arm(arm, TestClient(app), db_path, vaults_dir, patches, monkeypatch)

    return _build


# ---------------------------------------------------------------------------
# 断言核心：键集合（显式期望）+ 逐字段（对 fixture 绝对值）
# ---------------------------------------------------------------------------
def _item_keys(data: Any) -> List[str]:
    if not isinstance(data, list):
        return []
    return sorted({k for item in data if isinstance(item, dict) for k in item})


def _projection(rows: List[dict]) -> List[dict]:
    """剥掉易变字段后的投影：剩下的每个字段都必须逐值等于 fixture 期望。"""
    return [{k: v for k, v in row.items() if k not in VOLATILE_KEYS} for row in rows]


def assert_top_keys(tag: str, body: dict, expected) -> None:
    assert set(body) == set(expected), (
        f"{tag}: 顶层键集合不符 actual={sorted(body)} expected={sorted(expected)}"
    )


def assert_item_keys(tag: str, data: Any, expected) -> None:
    actual = _item_keys(data)
    assert actual == sorted(expected), (
        f"{tag}: data 项键集合不符 actual={actual} expected={sorted(expected)}"
    )


def assert_projection(tag: str, rows: List[dict], expected: List[dict]) -> None:
    actual = _projection(rows)
    assert actual == expected, (
        f"{tag}: 逐字段不等于 fixture 期望 || actual="
        + json.dumps(actual, ensure_ascii=False, sort_keys=True)
        + " || expected="
        + json.dumps(expected, ensure_ascii=False, sort_keys=True)
    )


def assert_read(tag: str, resp, *, expect_items: Optional[int] = None) -> dict:
    """读端点单臂断言：状态码、code/message、顶层键集合、项键集合、条数。"""
    assert resp.status_code == 200, f"{tag}: 期望 200，实际 {resp.status_code} :: {resp.text[:400]}"
    body = resp.json()
    assert_top_keys(tag, body, READ_TOP_KEYS)
    assert body["code"] == 0 and body["message"] == "success", f"{tag}: 信封不符 {body}"
    data = body.get("data")
    assert isinstance(data, list), f"{tag}: data 必须是 list，实际 {type(data).__name__}"
    if expect_items is not None:
        assert len(data) == expect_items, f"{tag}: 条数 {len(data)} 期望 {expect_items}"
        assert body["total"] == expect_items, f"{tag}: total {body['total']} 期望 {expect_items}"
    return body


def assert_write(tag: str, resp) -> dict:
    assert resp.status_code == 200, f"{tag}: 期望 200，实际 {resp.status_code} :: {resp.text[:400]}"
    body = resp.json()
    assert_top_keys(tag, body, WRITE_TOP_KEYS)
    assert body["code"] == 0 and body["message"] == "success", f"{tag}: 信封不符 {body}"
    assert isinstance(body.get("data"), dict), f"{tag}: data 必须是 dict"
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
# a：调用点收敛（开关 66 → 29；三族 13 处直连且 B 臂归零）
# ---------------------------------------------------------------------------
THREE_FAMILY_FUNCS = frozenset({
    "get_world_setting_list", "create_world_setting", "update_world_setting", "delete_world_setting",
    "get_foreshadowing_list", "create_foreshadowing", "update_foreshadowing", "delete_foreshadowing",
    "get_truths_compat",
    "get_memo_list", "create_memo", "update_memo", "delete_memo",
})

#: T-298 S1 删净 13 处后是 53；S2 再删 outlines+版本/characters 两族 15 处 ⇒ 38；
#: T-300 S3 删净 timeline/items/linkages 三族 9 处（38 − 9）；
#: T-302 S4 删净 item-trajectories/causality/emotions 三族 7 处（29 − 7）。
#: T-305 S5 删净 voice 四处 + story 三处共 7 处（22 − 7 ⇒ 15）。
#: T-306 S6 删净 arc-check 六处 + pipeline 两处共 8 处（15 − 8 ⇒ 7）；
#: S7 最后 7 处 = revision 4（execute_revision 是 else: 形态）+ proseforge/anomalies 3。
#: T-309 S7 删净最后 7 处（revision 4 + proseforge/anomalies 3）⇒ 开关归零 0。
REMAINING_LEGACY_SWITCHES = 0


def test_a_call_sites_collapsed_to_direct_connect() -> None:
    src = Path(creative_api.__file__).read_text(encoding="utf-8")

    # 单调守卫：每批都会改这些计数，钉成快照就是每批红一次的噪声；只许朝一个方向。
    # T-295 收口到 66 档；T-298 S1（B5 收尾第 1 刀）删三族 13 处 B 臂 ⇒ 53，S2 再删两族 15 处 ⇒ 38，
    # T-300 S3 删 timeline/items/linkages 三族 9 处 ⇒ 29；T-302 S4 再删 7 处 ⇒ 22；
    # T-305 S5 再删 7 处 ⇒ 15；T-306 S6 再删 8 处 ⇒ 7（S7 收最后 7 处）。
    assert src.count("_creative_svc") == 0, (
        "S8 之后连 getter 的 def 都不许留（实为 " + str(src.count("_creative_svc")) + "）"
    )
    assert src.count("CREATIVE.") >= 66, (
        "直连点只许增不许减（T-295 收口时是 66，实为 " + str(src.count("CREATIVE.")) + "）"
    )
    assert src.count("if not _CREATIVE_LEGACY_SQL_AB:") == REMAINING_LEGACY_SWITCHES, (
        "B 臂开关只许降不许升（T-309 S7 删净最后 7 处、开关归零后是 "
        + str(REMAINING_LEGACY_SWITCHES)
        + "，实为 "
        + str(src.count("if not _CREATIVE_LEGACY_SQL_AB:"))
        + "）"
    )
    assert src.count("if _svc is not None") == 0, (
        "getter 分支必须归零（T-295 收口，实为 " + str(src.count("if _svc is not None")) + "）"
    )

    tree = ast.parse(src)
    seen: Dict[str, int] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef) and node.name in THREE_FAMILY_FUNCS:
            body = ast.get_source_segment(src, node) or ""
            seen[node.name] = body.count("_svc")
            assert "CREATIVE." in body, f"{node.name} 没有直连 CREATIVE"
            # T-298 S1 收紧：三族函数体里 B 臂开关必须归零，且不许再有内联连接
            assert "_CREATIVE_LEGACY_SQL_AB" not in body, f"{node.name} 仍有 B 臂开关"
            assert "get_db()" not in body, f"{node.name} 仍有内联 get_db()"
            assert "SELECT " not in body and "INSERT " not in body, f"{node.name} 仍有内联 SQL"
    assert set(seen) == THREE_FAMILY_FUNCS, f"三族函数集合不符: {sorted(set(seen) ^ THREE_FAMILY_FUNCS)}"
    assert sum(seen.values()) == 0, f"三族函数里仍有 _svc 残留: {seen}"


def test_a_creative_local_is_thin_forward_only() -> None:
    """直连点不得复制业务逻辑：源码里不许出现 SQL / 游标 / 连接。"""
    src = Path(creative_local.__file__).read_text(encoding="utf-8")
    code_lines = [line for line in src.splitlines() if not line.strip().startswith("#")]
    for forbidden in ("SELECT ", "INSERT ", "UPDATE ", "DELETE ", "execute(", "get_standalone_db"):
        assert not any(forbidden in line for line in code_lines), (
            f"creative_local 里出现了业务逻辑成分: {forbidden}"
        )
    assert creative_local.CREATIVE.__class__ is CreativeService
    assert "CREATIVE = CreativeService()" in src


def test_a_local_getter_and_switch_are_gone() -> None:
    """S8（T-311）：恒 None 的本地空壳与 A/B 开关块一并删除，两者都不许回流。

    旧断言是「def 还在 + docstring 里写着 P1-9 + 开关说明注释还在」—— 那是过渡期形态。
    S8 之后方向翻过来，而且更硬：模块上取不到（连「留着但恒 None」都拦）、源码里搜不到。
    """
    assert not hasattr(creative_api, "_creative_svc"), "S8 已删的本地解析点又回来了"
    assert not hasattr(creative_api, "_CREATIVE_LEGACY_SQL_AB"), "S8 已删的 A/B 开关又回来了"
    src = Path(creative_api.__file__).read_text(encoding="utf-8")
    assert "_creative_svc" not in src
    assert "_CREATIVE_LEGACY_SQL_AB" not in src


# ---------------------------------------------------------------------------
# b：读端点单臂断言（键集合 + 逐字段绝对值）——三族 + truths 兼容端点 + 边界
# ---------------------------------------------------------------------------
MEMO_KEYS = frozenset({
    "id", "novelId", "title", "content", "category", "isPinned", "status", "createdAt", "updatedAt", "deletedAt",
})
WORLD_KEYS = frozenset({
    "id", "novel_id", "category", "name", "description", "rules", "created_at", "updated_at",
    "map_type", "coords_2d", "coords_3d", "node_type", "parent_id", "coordinate_x", "coordinate_y",
    "status", "deleted_at",
})
FORESHADOW_CAMEL_KEYS = frozenset({
    "id", "novelId", "title", "description", "plantChapter", "resolveChapter", "status", "priority",
    "createdAt", "updatedAt", "category", "recoveryLevel", "isTruthFile", "importance", "isRevealed",
    "revealChapter", "deletedAt",
})
FORESHADOW_SNAKE_KEYS = frozenset({
    "id", "novel_id", "title", "description", "plant_chapter", "resolve_chapter", "status", "priority",
    "created_at", "updated_at", "category", "recovery_level", "is_truth_file", "importance",
    "is_revealed", "reveal_chapter", "deleted_at",
})


def _memo_proj(title: str, content: str, category: str, pinned: bool) -> dict:
    return {"title": title, "content": content, "category": category, "isPinned": pinned,
            "novelId": NOVEL_ID, "status": "active"}


def _world_proj(category: str, name: str, description: str, rules: str) -> dict:
    return {"category": category, "name": name, "description": description, "rules": rules,
            "novel_id": NOVEL_ID, "map_type": "location", "coords_2d": "", "coords_3d": "",
            "node_type": "", "parent_id": None, "coordinate_x": 0.0, "coordinate_y": 0.0,
            "status": "active"}


def _foreshadow_proj(snake: bool, title: str, description: str, category: str, recovery: str,
                     priority: int, is_truth: bool, is_revealed: bool) -> dict:
    if snake:
        return {"title": title, "description": description, "category": category,
                "recovery_level": recovery, "priority": priority,
                "is_truth_file": int(is_truth), "is_revealed": int(is_revealed),
                "plant_chapter": "", "resolve_chapter": "", "reveal_chapter": "",
                "status": "planted", "importance": "normal", "novel_id": NOVEL_ID}
    return {"title": title, "description": description, "category": category,
            "recoveryLevel": recovery, "priority": priority,
            "isTruthFile": is_truth, "isRevealed": is_revealed,
            "plantChapter": "", "resolveChapter": "", "revealChapter": "",
            "status": "planted", "importance": "normal", "novelId": NOVEL_ID}


#: (label, path, 期望条数, 期望项键集合, 期望逐字段投影)
#:   期望值全部来自上面的 fixture 常量，不是从响应里抄的。
READ_CASES = [
    (
        "memos/list", f"/api/creative/memos/list?novel_id={NOVEL_ID}", 3, MEMO_KEYS,
        [_memo_proj("备忘-甲", "内容甲", "general", True),
         _memo_proj("备忘-乙", "内容乙", "plot", False),
         _memo_proj("备忘-丙", "内容丙", "general", False)],
    ),
    (
        "world/list", f"/api/creative/world/list?novel_id={NOVEL_ID}", 3, WORLD_KEYS,
        [_world_proj("势力", "听雪楼", "杀手组织", '["不接单"]'),
         _world_proj("地理", "苍梧山", "山势险峻", "[]"),
         _world_proj("规则", "灵气枯竭", "百年一枯", "[]")],
    ),
    (
        "foreshadowings/list", f"/api/creative/foreshadowings/list?novel_id={NOVEL_ID}", 3,
        FORESHADOW_CAMEL_KEYS,
        [_foreshadow_proj(False, "伏笔-丙", "旧约", "worldview", "S", 3, True, False),
         _foreshadow_proj(False, "伏笔-乙", "玉佩", "character", "A", 2, False, False),
         _foreshadow_proj(False, "伏笔-甲", "断剑", "mainline", "B", 1, True, False)],
    ),
    (
        "foreshadowings/list-truth",
        f"/api/creative/foreshadowings/list?novel_id={NOVEL_ID}&is_truth_file=1", 2,
        FORESHADOW_CAMEL_KEYS,
        [_foreshadow_proj(False, "伏笔-丙", "旧约", "worldview", "S", 3, True, False),
         _foreshadow_proj(False, "伏笔-甲", "断剑", "mainline", "B", 1, True, False)],
    ),
    (
        "truths/list", f"/api/creative/truths/list?novel_id={NOVEL_ID}", 2, FORESHADOW_SNAKE_KEYS,
        [_foreshadow_proj(True, "伏笔-丙", "旧约", "worldview", "S", 3, True, False),
         _foreshadow_proj(True, "伏笔-甲", "断剑", "mainline", "B", 1, True, False)],
    ),
    (
        "memos/list-other-novel", f"/api/creative/memos/list?novel_id={OTHER_NOVEL_ID}", 1, MEMO_KEYS,
        [{"title": "别的作品备忘", "content": "干扰", "category": "general", "isPinned": False,
          "novelId": OTHER_NOVEL_ID, "status": "active"}],
    ),
    ("world/list-empty", "/api/creative/world/list?novel_id=123456789", 0, None, []),
]


@pytest.mark.parametrize("label,path,expect_items,expect_keys,expect_rows", READ_CASES, ids=[c[0] for c in READ_CASES])
def test_b_read_single_arm(build_arm, label, path, expect_items, expect_keys, expect_rows) -> None:
    arm = build_arm("service")
    body = assert_read(label, arm.request("GET", path), expect_items=expect_items)
    data = body["data"]

    if expect_keys is not None:
        assert_item_keys(label, data, expect_keys)
    assert len(data) == len(expect_rows), f"{label}: 条数 {len(data)} 期望 {len(expect_rows)}"
    assert_projection(label, data, expect_rows)


def test_b_never_touches_inline_sql(build_arm, monkeypatch) -> None:
    """"跑的是哪一臂"必须可证：三族端点 0 次内联连接（B 臂已删，内联 SQL 归零）。"""
    calls = {"n": 0}
    real_get_db = creative_api.get_db

    async def _counting():
        calls["n"] += 1
        return await real_get_db()

    arm = build_arm("service")
    monkeypatch.setattr(creative_api, "get_db", _counting)
    for case in READ_CASES[:5]:
        assert arm.request("GET", case[1]).status_code == 200
    assert arm.request("POST", "/api/creative/memos", {
        "novel_id": NOVEL_ID, "title": "无内联", "content": "x", "category": "general", "is_pinned": 0,
    }).status_code == 200
    assert calls["n"] == 0, f"三族端点仍走内联 SQL（get_db 命中 {calls['n']} 次）"


# ---------------------------------------------------------------------------
# c：写族落库 SELECT 校验（绝对值）
# ---------------------------------------------------------------------------
WRITE_CASES = {
    "memo": {
        "create_path": "/api/creative/memos",
        "create_body": {
            "novel_id": NOVEL_ID, "title": "新备忘", "content": "正文",
            "category": "plot", "is_pinned": 1,
        },
        "create_keys": frozenset({
            "id", "novel_id", "title", "content", "category", "is_pinned", "created_at", "updated_at",
        }),
        "row_path": "/api/creative/memos/{}",
        "update_body": {"title": "新备忘-改", "is_pinned": 0},
        "missing_detail": "备忘录不存在",
        "select": "SELECT title, content, category, is_pinned, novel_id FROM memos WHERE id=?",
        "insert_expected": ("新备忘", "正文", "plot", 1, NOVEL_ID),
        "updated_expected": ("新备忘-改", "正文", "plot", 0, NOVEL_ID),
    },
    "world_setting": {
        "create_path": "/api/creative/world",
        "create_body": {
            "novel_id": NOVEL_ID, "category": "势力", "name": "新设定",
            "description": "描述", "rules": '["规则一"]',
        },
        "create_keys": frozenset({
            "id", "novel_id", "category", "name", "description", "rules", "created_at", "updated_at",
        }),
        "row_path": "/api/creative/world/{}",
        "update_body": {"name": "新设定-改", "rules": "[]"},
        "missing_detail": "世界观设定不存在",
        "select": "SELECT name, category, description, rules FROM world_settings WHERE id=?",
        "insert_expected": ("新设定", "势力", "描述", '["规则一"]'),
        "updated_expected": ("新设定-改", "势力", "描述", "[]"),
    },
    "foreshadowing": {
        "create_path": "/api/creative/foreshadowings",
        "create_body": {
            "novel_id": NOVEL_ID, "title": "新伏笔", "description": "描述",
            "category": "detail", "recovery_level": "C", "priority": 4,
        },
        "create_keys": frozenset({
            "id", "novel_id", "title", "description", "category", "recovery_level",
            "plant_chapter", "resolve_chapter", "status", "priority", "is_truth_file",
            "importance", "is_revealed", "reveal_chapter", "created_at", "updated_at",
        }),
        "row_path": "/api/creative/foreshadowings/{}",
        "update_body": {"title": "新伏笔-改", "status": "resolved"},
        "missing_detail": "伏笔不存在",
        "select": "SELECT title, category, recovery_level, priority, status FROM foreshadowings WHERE id=?",
        "insert_expected": ("新伏笔", "detail", "C", 4, "planted"),
        "updated_expected": ("新伏笔-改", "detail", "C", 4, "resolved"),
    },
}


@pytest.mark.parametrize("family", list(WRITE_CASES), ids=list(WRITE_CASES))
def test_c_write_cycle_and_db_landing(build_arm, family) -> None:
    case = WRITE_CASES[family]
    arm = build_arm("service")

    # --- create：键集合 + 请求字段原样回显 + 落库 ---
    body = assert_write(f"{family}/create", arm.request("POST", case["create_path"], case["create_body"]))
    created = body["data"]
    assert set(created) == set(case["create_keys"]), (
        f"{family}/create: 响应字段集合不符 {sorted(created)} != {sorted(case['create_keys'])}"
    )
    for field, value in case["create_body"].items():
        assert created[field] == value, f"{family}/create: 字段 {field} 回显 {created[field]!r} != {value!r}"
    row_id = created["id"]

    landed = arm.rows(case["select"], (row_id,))
    assert len(landed) == 1, f"{family}/create: 落库行缺失"
    assert tuple(landed[0].values()) == case["insert_expected"]

    # --- update：updated_fields 原样回显 + 落库 ---
    body = assert_write(f"{family}/update", arm.request("PUT", case["row_path"].format(row_id), case["update_body"]))
    updated = body["data"]
    assert set(updated) == {"id", "updated_fields"}, f"{family}/update: 字段集合 {sorted(updated)}"
    assert updated["id"] == row_id
    assert updated["updated_fields"] == case["update_body"], (
        f"{family}/update: updated_fields {updated['updated_fields']} != {case['update_body']}"
    )
    assert tuple(arm.rows(case["select"], (row_id,))[0].values()) == case["updated_expected"]

    # --- update 不存在的 id ⇒ 404 且文案固定（错误语义也被钉住） ---
    missing = arm.request("PUT", case["row_path"].format(999999), case["update_body"])
    assert missing.status_code == 404, f"{family}/update(404): 实际 {missing.status_code}"
    assert missing.json() == {"detail": case["missing_detail"]}, f"{family}/update(404): {missing.json()}"

    # --- delete：删除协议 + 主表 + world_model.db 同步 ---
    body = assert_write(f"{family}/delete", arm.request("DELETE", case["row_path"].format(row_id)))
    deleted = body["data"]
    assert set(deleted) == {"deleted_id", "world_model_synced"}, f"{family}/delete: 字段集合 {sorted(deleted)}"
    assert deleted["deleted_id"] == row_id
    assert deleted["world_model_synced"] is True, "fixture 备了 world_model.db，同步必须命中"
    assert arm.rows(case["select"], (row_id,)) == [], f"{family}/delete: 主表行没删掉"


def test_c_delete_syncs_world_model(build_arm) -> None:
    """删族风险面（T-279 §7-6）：对 world_model.db 的副作用必须真的发生且不误伤。"""
    arm = build_arm("service")

    probe = (
        "SELECT COUNT(*) FROM entities_index WHERE name='苍梧山' AND entity_type='location' AND branch_id='main'"
    )
    legacy_all = "SELECT COUNT(*) FROM legacy_id_map WHERE old_table='world_settings'"

    def _legacy(old_id):
        return arm.wm_scalar(
            "SELECT COUNT(*) FROM legacy_id_map WHERE old_id=? AND old_table='world_settings'", (old_id,)
        )

    assert (arm.wm_scalar(probe), arm.wm_scalar(legacy_all)) == (1, 3), "fixture world_model 没备好"

    row_id = arm.rows("SELECT id FROM world_settings WHERE name='苍梧山'")[0]["id"]
    assert _legacy(str(row_id)) == 1

    body = assert_write("world/delete(world_model)", arm.request("DELETE", f"/api/creative/world/{row_id}"))
    assert body["data"]["deleted_id"] == row_id
    assert body["data"]["world_model_synced"] is True

    assert arm.wm_scalar(probe) == 0, "entities_index 未同步删除"
    assert _legacy(str(row_id)) == 0, "legacy_id_map 未同步删除该 id"
    assert arm.wm_scalar(legacy_all) == 2, "legacy_id_map 多删了别的行"


# ---------------------------------------------------------------------------
# d：唯一真源 = 本地 CREATIVE（S8 删掉域解析点后，改成**正向灵敏度**证据）
# ---------------------------------------------------------------------------
def test_d_reads_go_through_the_local_singleton(build_arm) -> None:
    """S8（T-311）：数据源只可能是本地 CREATIVE —— 把 CREATIVE 换掉，读端点必须跟着换。

    旧断言是「把影子服务注入 _creative_svc，再证明它一次都没被调用」；注入点被删之后
    那样写会退化成恒真（影子永远注不进去）。改成正向证据（更强）：影子换进 CREATIVE
    之后端点必须真的调到它 —— 若结果仍来自别处（内联 SQL / 第二个服务对象），这里就红。
    """
    assert not hasattr(creative_api, "_creative_svc"), "S8 之后不该再有域解析点"
    decoy = _DecoyCreative()
    arm = build_arm("decoy_read")
    arm._patches.append((creative_api, "CREATIVE", decoy))
    try:
        # 影子服务喂回的形状不是 list，端点可能 500 —— 那也算「确实经过它」
        arm.request("GET", f"/api/creative/memos/list?novel_id={NOVEL_ID}")
    except Exception:
        pass
    assert decoy.calls == ["list_memos"], f"读端点没经过本地 CREATIVE: {decoy.calls}"


def test_d_writes_go_through_the_local_singleton(build_arm) -> None:
    """写端点同样只有一条路：影子接管 CREATIVE ⇒ 响应来自影子，主表一行都不许多。"""
    decoy = _DecoyCreative()
    arm = build_arm("decoy_write")
    arm._patches.append((creative_api, "CREATIVE", decoy))
    body = {"novel_id": NOVEL_ID, "title": "影子写入", "content": "x", "category": "general", "is_pinned": 0}

    created = arm.request("POST", "/api/creative/memos", body).json()["data"]
    assert decoy.calls == ["create_memo"], f"写端点没经过本地 CREATIVE: {decoy.calls}"
    assert created.get("decoy") is True, "响应必须原样来自影子服务（CREATIVE 就是唯一真源）"
    landed = arm.rows("SELECT COUNT(*) AS n FROM memos WHERE novel_id=?", (NOVEL_ID,))[0]["n"]
    assert landed == 3, f"影子服务没碰库 ⇒ 主表行数不该变（实为 {landed}）"


# ---------------------------------------------------------------------------
# e：断言灵敏度（反向验证的自动化形态）——少一个字段 / 改一个值 / 少一个顶层键必须红
# ---------------------------------------------------------------------------
def test_e_harness_catches_missing_field(build_arm) -> None:
    arm = build_arm("service")
    good = arm.request("GET", f"/api/creative/memos/list?novel_id={NOVEL_ID}").json()

    drifted = json.loads(json.dumps(good))
    drifted["data"] = [{k: v for k, v in row.items() if k != "category"} for row in drifted["data"]]

    with pytest.raises(AssertionError) as excinfo:
        assert_item_keys("漂移/字段缺失", _as_resp(drifted).json()["data"], MEMO_KEYS)
    assert "项键集合" in str(excinfo.value), str(excinfo.value)

    with pytest.raises(AssertionError) as excinfo:
        assert_projection("漂移/字段缺失", _as_resp(drifted).json()["data"], READ_CASES[0][4])
    assert "逐字段不等于" in str(excinfo.value), str(excinfo.value)


def test_e_harness_catches_value_drift(build_arm) -> None:
    arm = build_arm("service")
    good = arm.request("GET", f"/api/creative/world/list?novel_id={NOVEL_ID}").json()

    drifted = json.loads(json.dumps(good))
    drifted["data"][0]["name"] = "被改过的名字"

    with pytest.raises(AssertionError) as excinfo:
        assert_projection("漂移/值不同", _as_resp(drifted).json()["data"], READ_CASES[1][4])
    assert "逐字段不等于" in str(excinfo.value), str(excinfo.value)


def test_e_harness_catches_missing_top_level_key(build_arm) -> None:
    arm = build_arm("service")
    good = arm.request("GET", f"/api/creative/truths/list?novel_id={NOVEL_ID}").json()

    drifted = json.loads(json.dumps(good))
    drifted.pop("total", None)

    with pytest.raises(AssertionError) as excinfo:
        assert_top_keys("漂移/顶层键缺失", _as_resp(drifted).json(), READ_TOP_KEYS)
    assert "顶层键集合" in str(excinfo.value), str(excinfo.value)

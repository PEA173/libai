"""T-295（B5 切片 7）：revision 4 处 + proseforge/anomalies 3 处 —— T-309 S7 收尾为 A-only。

S7 之前本文件是 A/B 对冲：A 臂走 `CREATIVE.xxx`，B 臂走 `if not _CREATIVE_LEGACY_SQL_AB:`
后面的内联实现，同一 fixture 两臂对打、递归形状 + 逐字段全等。

T-309 把这 7 处 B 臂整段删净（开关 7 → 0），对冲的另一半不存在了。A-only 的等价强度
**不是少断言，而是换标尺**：

| | 旧（A/B 对冲） | 新（A-only） |
|---|---|---|
| 参照物 | 活 B 臂（同一份代码里的内联实现） | **S7 之前的 A 臂冻结 canon**（GOLDEN，18 例） |
| 判据 | 状态码 + 递归形状（含嵌套键集合）+ 递归逐值 | 同左，一条不少 |
| 覆盖 | 7 处端点 | 7 处端点 + 5 例边界（422 x3 / 404 / 空库 x2 / 最新槽位） |
| 写族 | 两臂各自的落库行 | 落库行 + 清理证据（_restore 回 baseline） |

GOLDEN 的来历（可复核）：`docs/t309_canon/canon_pre.json` 由 `docs/t309_canon_probe.py pre`
在**改动前的 A 臂**（`_CREATIVE_LEGACY_SQL_AB = False`）上录制，post 再录一份逐例全等，
差异 0/18。冻结进来的只有 status + body（落库行另由写族用例断言）。

S6 实测交回、本批必须钉住的三件事
--------------------------------
1. `execute_revision` 是 **else: 形态** ⇒ 删 B 臂不能连带删掉 else 之后的共用语句
   （`chapter_versions.record_revision_snapshot`）：源码位置 + **行为**（落库行）双向断言；
2. `get_all_anomalies` 的开关嵌在 `try:` 里、**也是 else: 形态** ⇒ `try/except` 结构必须保留：
   AST 断言 + 行为断言（把服务方法换成炸弹，异常仍被兜住、响应变 success=false）；
3. `apply_preview_slot` **不是** else 形态，但它是**写端点** ⇒ 落库 SELECT + 清理证据必修。

门（与任务书对齐）
------------------
a 7 处删净：开关 0、每函数跨度上限、无内联痕迹、CREATIVE. 66、getter 只剩 def；
b revision 4 处 canon 全等 + execute 的 pf_chapter_versions 落库 + 清理；
c proseforge/anomalies 3 处 canon 全等 + apply-preview 落库 + 最新槽位回退；
d else 形态专项（源码 AST + 行为）；
e 方向性断言：7 个服务方法全被直连、creative_api.get_db 0 次、开关取值失活；
f 反向验证：A 臂换 raise ⇒ canon 必红（2 族以上），且源码 sha256 不变；
g LLM 炸弹：本批 0 次模型调用；
h 灵敏度：canon 判据对嵌套值/嵌套键漂移必须红。
"""
from __future__ import annotations

import ast
import hashlib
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

NOVEL_ID = 990295
OTHER_NOVEL_ID = 770295
CHAPTER_ID = "ch295-1"
SLOT_ID = "slot295-new"
OLDER_SLOT_ID = "slot295-old"
MISSING_CHAPTER = "ch295-absent"
MISSING_CHAPTER_REVIEW = "该章节尚未审读"

#: 本切片 7 处
SLICE_FUNCS = frozenset({
    "adapt_revision_findings", "plan_revision", "execute_revision", "full_revision_run",
    "get_chapter_review_report", "get_all_anomalies", "apply_preview_slot",
})

#: 本切片 7 处必须摸到的服务方法名（方向性抓手）
SLICE_SERVICE_METHODS = frozenset({
    "revision_adapt", "revision_plan", "revision_execute", "revision_full_run",
    "chapter_review", "all_anomalies", "apply_preview_slot",
})

#: S7 之后每处函数的行数上限（只许缩不许涨；实测 adapt 5 / plan 5 / execute 13 /
#: full-run 6 / review 6 / anomalies 8 / apply-preview 9 行，含 def 与 docstring）
MAX_SPAN = {
    "adapt_revision_findings": 5,
    "plan_revision": 5,
    "execute_revision": 13,
    "full_revision_run": 6,
    "get_chapter_review_report": 6,
    "get_all_anomalies": 8,
    "apply_preview_slot": 9,
}

#: B 臂的六种实现痕迹（S7 之后一个都不许在 7 个函数体里出现）
B_ARM_MARKERS = (
    "app.services.proseforge.revision",
    "FROM review_reports",
    "AnomaliesBroker",
    "UPDATE chapters",
    "UPDATE pf_workspace_slots",
    "get_db()",
    "# B 臂",
)

#: 全文件开关数（S7 归零后只许保持 0）
REMAINING_LEGACY_SWITCHES = 0
#: T-295 收口时全文件的直连点数（删 B 臂不该改变它）
DIRECT_CONNECT_SITES_MIN = 66
#: S8 之后的 creative.py 行数上限（实测 2,703；只许降）
MAX_FILE_LINES = 2735

APP_SCHEMA = """
CREATE TABLE novels (id INTEGER PRIMARY KEY, title TEXT);
CREATE TABLE chapters (
    id TEXT PRIMARY KEY,
    novel_id INTEGER,
    chapter_no INTEGER,
    chapter_number INTEGER DEFAULT 0,
    title TEXT DEFAULT '',
    content TEXT DEFAULT '',
    updated_at TEXT,
    published_at TEXT,
    published_version INTEGER DEFAULT 0
);
CREATE TABLE review_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT NOT NULL,
    chapter_id TEXT DEFAULT '',
    review_type TEXT DEFAULT 'full',
    summary TEXT DEFAULT '',
    poisons TEXT DEFAULT '[]',
    logic_holes TEXT DEFAULT '[]',
    style_review TEXT DEFAULT '{}',
    created_at TEXT
);
CREATE TABLE pf_workspace_slots (
    slot_id TEXT PRIMARY KEY,
    novel_id TEXT,
    slug TEXT,
    title TEXT,
    created_at TEXT,
    active INTEGER DEFAULT 1,
    status TEXT DEFAULT 'pending',
    content TEXT
);
CREATE TABLE pf_chapter_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT,
    chapter_no INTEGER,
    version_no INTEGER DEFAULT 1,
    content TEXT,
    created_at TEXT,
    chapter_id TEXT DEFAULT '',
    source TEXT DEFAULT '',
    revision_id TEXT DEFAULT '',
    word_count INTEGER DEFAULT 0,
    published INTEGER DEFAULT 0,
    published_at TEXT
);
CREATE TABLE pf_story_contracts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT,
    chapter_no INTEGER,
    contract_type TEXT,
    contract_json TEXT,
    created_at TEXT
);
CREATE TABLE pf_story_commits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT,
    chapter_no INTEGER,
    commit_json TEXT,
    created_at TEXT
);
CREATE TABLE foreshadowings (
    id INTEGER PRIMARY KEY,
    novel_id INTEGER,
    title TEXT,
    plant_chapter INTEGER,
    is_revealed INTEGER DEFAULT 0
);
"""

CHAPTER_OLD_CONTENT = "旧正文：他顿了顿，才开口。"
CHAPTER_NEW_CONTENT = "沙盒里的新正文：他停了片刻，才开口。"
OLDER_SLOT_CONTENT = "更早的沙盒正文（不该被选中）"

#: 写族落库校验的业务表
BUSINESS_TABLES = (
    "chapters", "review_reports", "pf_workspace_slots", "pf_chapter_versions",
    "pf_story_contracts", "pf_story_commits", "foreshadowings",
)


def _seed_app_db(db_path: Path, *, seeded: bool = True) -> None:
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(APP_SCHEMA)
        if not seeded:
            conn.commit()
            return
        conn.executemany("INSERT INTO novels (id, title) VALUES (?,?)",
                         [(NOVEL_ID, "雨夜"), (OTHER_NOVEL_ID, "无关小说")])
        conn.execute(
            "INSERT INTO chapters (id, novel_id, chapter_no, chapter_number, title, content, updated_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (CHAPTER_ID, NOVEL_ID, 1, 1, "第一章", CHAPTER_OLD_CONTENT, "2026-10-01T00:00:00"),
        )
        conn.executemany(
            "INSERT INTO review_reports"
            " (novel_id, chapter_id, review_type, summary, poisons, logic_holes, style_review, created_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            [
                # 旧一条：ORDER BY id DESC 必须选到下面那条「最新报告」
                (str(NOVEL_ID), CHAPTER_ID, "full", "旧报告",
                 "[]", "[]", "{}", "2026-10-01T00:00:00"),
                (str(NOVEL_ID), CHAPTER_ID, "incremental", "最新报告",
                 json.dumps([{"type": "poison"}], ensure_ascii=False),
                 json.dumps([{"hole": "断剑复生"}], ensure_ascii=False),
                 json.dumps({"tone": "冷"}, ensure_ascii=False),
                 "2026-10-02T00:00:00"),
                # 别的章节：不许串进来
                (str(NOVEL_ID), MISSING_CHAPTER, "full", "别人的报告",
                 "[]", "[]", "{}", "2026-10-03T00:00:00"),
            ],
        )
        conn.executemany(
            "INSERT INTO pf_workspace_slots"
            " (slot_id, novel_id, slug, title, created_at, active, status, content)"
            " VALUES (?,?,?,?,?,?,?,?)",
            [
                # created_at 更新的是 SLOT_ID ⇒ slot_id 为空时必须选它
                (SLOT_ID, str(NOVEL_ID), "ch1", "第一章", "2026-10-05T00:00:00", 1,
                 "preview", CHAPTER_NEW_CONTENT),
                (OLDER_SLOT_ID, str(NOVEL_ID), "ch1", "第一章", "2026-10-04T00:00:00", 1,
                 "preview", OLDER_SLOT_CONTENT),
                # 非 preview 的槽位：不许被读取
                ("slot295-applied", str(NOVEL_ID), "ch1", "第一章", "2026-10-06T00:00:00", 1,
                 "applied", "已应用过的正文"),
            ],
        )
        conn.executemany(
            "INSERT INTO pf_story_contracts (novel_id, chapter_no, contract_type, contract_json, created_at)"
            " VALUES (?,?,?,?,?)",
            [
                (str(NOVEL_ID), 1, "chapter", "{}", "2026-10-01T00:00:00"),
                (str(NOVEL_ID), 2, "chapter", "{}", "2026-10-01T00:00:00"),
            ],
        )
        # 只提交了第 1 章 ⇒ story_health 一条「有合同无提交」warning
        conn.execute(
            "INSERT INTO pf_story_commits (novel_id, chapter_no, commit_json, created_at)"
            " VALUES (?,?,?,?)",
            (str(NOVEL_ID), 1, json.dumps({"word_count": 120}, ensure_ascii=False),
             "2026-10-01T00:00:00"),
        )
        conn.executemany(
            "INSERT INTO foreshadowings (id, novel_id, title, plant_chapter, is_revealed) VALUES (?,?,?,?,?)",
            [
                (11, NOVEL_ID, "玉佩的裂纹", 3, 0),
                (12, NOVEL_ID, "断剑归鞘", 4, 0),
                (13, NOVEL_ID, "已回收的旧账", 1, 1),  # 已回收：不许进异常列表
            ],
        )
        conn.commit()
    finally:
        conn.close()


def _rows(db_path: Path, table: str) -> List[dict]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM " + table).fetchall()]
    finally:
        conn.close()


def _snapshot(db_path: Path) -> Dict[str, List[dict]]:
    """写族落库校验用的整库业务表快照。"""
    return {table: _rows(db_path, table) for table in BUSINESS_TABLES}


def _restore(db_path: Path) -> None:
    """写族用例的清理证据：把 fixture 库恢复成 baseline（含删掉跑出来的版本行）。"""
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("DELETE FROM pf_chapter_versions")
        conn.execute("UPDATE chapters SET content=?, updated_at=? WHERE id=?",
                     (CHAPTER_OLD_CONTENT, "2026-10-01T00:00:00", CHAPTER_ID))
        conn.execute("UPDATE pf_workspace_slots SET status='preview', content=? WHERE slot_id=?",
                     (CHAPTER_NEW_CONTENT, SLOT_ID))
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------
# LLM 炸弹（本批一处模型调用都不许发生）
# ---------------------------------------------------------------
AGENT_MODULES = (
    "continuity", "character", "prose", "plot", "reader", "detail", "chief_editor",
)


@pytest.fixture
def llm_bombs(monkeypatch):
    """网关 + 7 个 agent 模块的 call_llm + 审读入口，全部换成会炸的假实现。

    本批 7 处都是纯文本变换/本地 SQL（T-295 实测 revision 两处不走 LLM），所以断言的是
    **0 次调用**，炸弹只是兜底：谁偷偷塞进一条模型调用就立刻红。
    """
    import importlib

    import app.core.llm_helper as llm_helper

    calls: List[str] = []

    def _make(name: str):
        async def _boom(*_args, **_kwargs):
            calls.append(name)
            raise AssertionError("LLM 被真调用（本批 7 处都不该摸模型）: " + name)

        return _boom

    monkeypatch.setattr(llm_helper, "call_llm", _make("llm_helper.call_llm"))
    for name in AGENT_MODULES:
        module = importlib.import_module("app.services.proseforge.agents." + name)
        monkeypatch.setattr(module, "call_llm", _make("agents." + name))
    try:
        from app.services.ai_helper import AIService

        monkeypatch.setattr(
            AIService, "proseforge_review_chapter",
            staticmethod(_make("AIService.proseforge_review_chapter")),
        )
    except Exception:  # 模块改名不构成本用例失败理由，但网关炸弹仍在
        pass
    return calls


# ---------------------------------------------------------------
# 记账代理 / 炸弹代理 / 臂
# ---------------------------------------------------------------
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


class _BoomCreative(_SpyCreative):
    """反向验证用：指定服务方法直接 raise RuntimeError（= 「A 臂换成 raise」）。"""

    def __init__(self, *names: str, delegate: Any = None) -> None:
        super().__init__(delegate)
        self._boom = set(names)

    def __getattr__(self, name: str):
        if name in getattr(self, "_boom", set()):
            def _raise(*_args: Any, **_kwargs: Any):
                raise RuntimeError("T-309 反向验证：A 臂被换成 raise（" + name + "）")

            return _raise
        return super().__getattr__(name)


class _Arm:
    """一臂：独立 app.db + 独立 TestClient + 自己的一整套 patch。"""

    def __init__(self, name, client, db_path, patches, mp) -> None:
        self.name = name
        self.client = client
        self.db_path = db_path
        self._patches = patches
        self._mp = mp

    def request(self, method: str, path: str, json_body: Optional[dict] = None,
                params: Optional[dict] = None):
        with self._mp.context() as scoped:
            for target, attr, value in self._patches:
                scoped.setattr(target, attr, value)
            return self.client.request(method, path, json=json_body, params=params)

    def rows(self, sql: str, params: tuple = ()) -> List[dict]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]
        finally:
            conn.close()


@pytest.fixture
def build_arm(tmp_path, monkeypatch):
    """唯一活体的构建器。「sql_switch」是历史参数：S8 之后开关对象本身已不存在。"""
    counters: Dict[str, int] = {}

    def _build(
        arm: str,
        *,
        seeded: bool = True,
        sql_switch: bool = False,
        spy: Optional[_SpyCreative] = None,
        db_calls: Optional[List[int]] = None,
    ) -> _Arm:
        counters[arm] = counters.get(arm, 0) + 1
        suffix = arm + str(counters[arm])
        db_path = tmp_path / ("app_" + suffix + ".db")
        _seed_app_db(db_path, seeded=seeded)

        # S8（T-311）：A/B 开关与本地解析点都已删除 ⇒ 再也无法被置位（传 True 也一样）。
        assert not hasattr(creative_api, "_CREATIVE_LEGACY_SQL_AB"), "S8 已删的 A/B 开关又回来了"
        assert not hasattr(creative_api, "_creative_svc"), "S8 已删的本地解析点又回来了"
        _ = sql_switch  # 历史参数：保留调用点，开关已失活到「对象不存在」
        patches: List[tuple] = [
            (paths, "DATABASE_PATH", db_path),
        ]
        if spy is not None:
            patches.append((creative_api, "CREATIVE", spy))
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


# ---------------------------------------------------------------
# canon 判据：递归形状（每个嵌套路径 + 类型）+ 递归逐值
# ---------------------------------------------------------------
def _shape(obj: Any, prefix: str = "") -> List[tuple]:
    out: List[tuple] = []
    if isinstance(obj, dict):
        for key in sorted(obj):
            path = prefix + "." + key
            out.append((path, type(obj[key]).__name__))
            out.extend(_shape(obj[key], path))
    elif isinstance(obj, list):
        for index, value in enumerate(obj):
            path = prefix + "[" + str(index) + "]"
            out.append((path, type(value).__name__))
            out.extend(_shape(value, path))
    return out


def _diff(a: Any, b: Any, prefix: str = "") -> List[str]:
    if type(a) is not type(b):
        return [prefix + ": 类型 " + type(a).__name__ + " != " + type(b).__name__]
    if isinstance(a, dict):
        out: List[str] = []
        for key in sorted(set(a) | set(b)):
            if key not in a:
                out.append(prefix + "." + key + ": 只在 canon")
            elif key not in b:
                out.append(prefix + "." + key + ": 只在响应")
            else:
                out.extend(_diff(a[key], b[key], prefix + "." + key))
        return out
    if isinstance(a, list):
        if len(a) != len(b):
            return [prefix + ": 长度 " + str(len(a)) + " != " + str(len(b))]
        out = []
        for index in range(len(a)):
            out.extend(_diff(a[index], b[index], prefix + "[" + str(index) + "]"))
        return out
    return [] if a == b else [prefix + ": " + repr(a) + " != " + repr(b)]


def assert_canon_body(tag: str, status: int, body: Any, golden: dict) -> Any:
    assert status == golden["status"], (
        tag + ": 状态码不一致 实际=" + str(status) + " canon=" + str(golden["status"]))
    shape_diff = sorted(set(_shape(body)) ^ set(_shape(golden["body"])))
    assert not shape_diff, tag + ": 递归形状（含嵌套键集合）与 canon 不一致: " + repr(shape_diff[:12])
    diffs = _diff(body, golden["body"])
    assert not diffs, tag + ": 与 canon 逐字段不相等 " + repr(diffs[:12])
    return body


def assert_canon(tag: str, resp, golden: dict) -> Any:
    assert resp.status_code == golden["status"], (
        tag + ": 状态码不一致 实际=" + str(resp.status_code) + " canon=" + str(golden["status"])
        + " :: " + resp.text[:400])
    return assert_canon_body(tag, resp.status_code, resp.json(), golden)


class _StubResponse:
    def __init__(self, body: dict) -> None:
        self._body = dict(body)
        self.status_code = self._body.pop("__status__", 200)
        self.text = json.dumps(self._body, ensure_ascii=False)

    def json(self) -> dict:
        return self._body


# ---------------------------------------------------------------
# 请求体 fixture（确定性：planner 的 seed 由 code + 正文前 200 字派生）
# ---------------------------------------------------------------
REVISION_TEXT = "他顿了顿，才开口。\r\n\r\n雨水顺着屋檐落下。"

AGENT_OUTPUT = {
    "findings": [
        {"level": "WARN", "message": "AI套话 [CHEN_MO_JI_MIAO]: '顿了顿'",
         "evidence": "他顿了顿", "suggestion": "换一个动作"},
        {"level": "WARN", "message": "AI套话过多: 6处", "evidence": "", "suggestion": ""},
    ]
}

#: adapt 的期望形状来源（Finding.to_dict 的 11 个键）
ADAPTED_FINDINGS = [
    {
        "source": "prose_agent", "code": "CHEN_MO_JI_MIAO", "severity": "warning",
        "message": "AI套话 [CHEN_MO_JI_MIAO]: '顿了顿'", "evidence": "顿了顿",
        "location": {"paragraph_idx": 0, "sentence_idx": None, "char_start": 1, "char_end": 4},
        "suggestion": "换一个动作", "metric": None, "basis": "", "benefits": "", "risks": "",
    },
    {
        "source": "prose_agent", "code": "AI_CLICHE_OVERFLOW", "severity": "warning",
        "message": "AI套话过多: 6处", "evidence": "",
        "location": None, "suggestion": "", "metric": None, "basis": "",
        "benefits": "", "risks": "",
    },
]

#: execute 的入参：一条会命中的替换 + 一条越界的（走 skipped 分支）
EXECUTE_ACTIONS = [
    {
        "op": "replace_phrase",
        "location": {"paragraph_idx": 0, "char_start": 1, "char_end": 4},
        "args": {"original": "顿了顿", "replacement": "停了片刻"},
        "source_findings": ["CHEN_MO_JI_MIAO"],
        "reason": "anti_ai套话 CHEN_MO_JI_MIAO → 停了片刻",
    },
    {
        "op": "replace_phrase",
        "location": {"paragraph_idx": 1, "char_start": 0, "char_end": 9999},
        "args": {"original": "不存在", "replacement": "x"},
        "source_findings": ["UNKNOWN"],
        "reason": "越界动作",
    },
]

ADAPT_BODY = {"agent_output": AGENT_OUTPUT, "text": REVISION_TEXT}
PLAN_BODY = {"text": REVISION_TEXT, "findings": ADAPTED_FINDINGS}
FULL_RUN_BODY = {"text": REVISION_TEXT, "agent_output": AGENT_OUTPUT}
FULL_RUN_FINDINGS_BODY = {"text": REVISION_TEXT, "findings": ADAPTED_FINDINGS}


def _execute_body(**extra) -> dict:
    body = {"text": REVISION_TEXT, "actions": EXECUTE_ACTIONS}
    body.update(extra)
    return body


EXECUTE_WRITE_BODY = _execute_body(
    novel_id=str(NOVEL_ID), chapter_id=CHAPTER_ID, revision_id="rev-309")
APPLY_PATH = "/api/creative/revision/apply-preview"
APPLY_PARAMS = {"novel_id": NOVEL_ID, "chapter_id": CHAPTER_ID, "slot_id": SLOT_ID}
APPLY_LATEST_PARAMS = {"novel_id": NOVEL_ID, "chapter_id": CHAPTER_ID}
APPLY_MISSING_PARAMS = {"novel_id": NOVEL_ID, "chapter_id": CHAPTER_ID,
                        "slot_id": "slot309-not-exist"}

#: 18 例端点对照表：(名称, method, path, json, params, seeded)
CASES = [
    ("01-revision-adapt", "POST", "/api/creative/revision/adapt", ADAPT_BODY, None, True),
    ("02-revision-plan", "POST", "/api/creative/revision/plan", PLAN_BODY, None, True),
    ("03-revision-execute-write", "POST", "/api/creative/revision/execute",
     EXECUTE_WRITE_BODY, None, True),
    ("04-revision-full-run-agent", "POST", "/api/creative/revision/full-run",
     FULL_RUN_BODY, None, True),
    ("05-revision-full-run-findings", "POST", "/api/creative/revision/full-run",
     FULL_RUN_FINDINGS_BODY, None, True),
    ("06-proseforge-review-hit", "GET", "/api/creative/proseforge-review/" + CHAPTER_ID,
     None, None, True),
    ("07-proseforge-review-miss", "GET",
     "/api/creative/proseforge-review/" + MISSING_CHAPTER_REVIEW, None, None, True),
    ("08-proseforge-review-empty-db", "GET",
     "/api/creative/proseforge-review/" + CHAPTER_ID, None, None, False),
    ("09-all-anomalies-hit", "GET", "/api/creative/all-anomalies/" + str(NOVEL_ID),
     None, None, True),
    ("10-all-anomalies-other", "GET",
     "/api/creative/all-anomalies/" + str(OTHER_NOVEL_ID), None, None, True),
    ("11-all-anomalies-empty-db", "GET", "/api/creative/all-anomalies/" + str(NOVEL_ID),
     None, None, False),
    ("12-apply-preview-slot", "POST", APPLY_PATH, None, APPLY_PARAMS, True),
    ("13-apply-preview-latest", "POST", APPLY_PATH, None, APPLY_LATEST_PARAMS, True),
    ("14-apply-preview-missing-slot", "POST", APPLY_PATH, None, APPLY_MISSING_PARAMS, True),
    ("15-adapt-empty-body-422", "POST", "/api/creative/revision/adapt", {}, None, True),
    ("16-execute-missing-field-422", "POST", "/api/creative/revision/execute",
     {"text": "x"}, None, True),
    ("17-all-anomalies-bad-param-422", "GET",
     "/api/creative/all-anomalies/not-an-int", None, None, True),
    ("18-unknown-route-404", "GET", "/api/creative/revision/does-not-exist", None, None, True),
]
CASE_IDS = [case[0] for case in CASES]

#: S7 之前的 A 臂冻结 canon（status + body；由 docs/t309_canon_probe.py pre 录制）
GOLDEN_JSON = r'''
{
 "01-revision-adapt": {
  "body": {
   "code": 0,
   "data": {
    "count": 2,
    "findings": [
     {
      "basis": "",
      "benefits": "",
      "code": "CHEN_MO_JI_MIAO",
      "evidence": "顿了顿",
      "location": {
       "char_end": 4,
       "char_start": 1,
       "paragraph_idx": 0,
       "sentence_idx": null
      },
      "message": "AI套话 [CHEN_MO_JI_MIAO]: '顿了顿'",
      "metric": null,
      "risks": "",
      "severity": "warning",
      "source": "prose_agent",
      "suggestion": "换一个动作"
     },
     {
      "basis": "",
      "benefits": "",
      "code": "AI_CLICHE_OVERFLOW",
      "evidence": "",
      "location": null,
      "message": "AI套话过多: 6处",
      "metric": null,
      "risks": "",
      "severity": "warning",
      "source": "prose_agent",
      "suggestion": ""
     }
    ]
   },
   "message": "success"
  },
  "method": "POST",
  "path": "/api/creative/revision/adapt",
  "status": 200
 },
 "02-revision-plan": {
  "body": {
   "code": 0,
   "data": {
    "actions": [
     {
      "args": {
       "original": "顿了顿",
       "replacement": "顿了顿"
      },
      "location": {
       "char_end": 4,
       "char_start": 1,
       "paragraph_idx": 0
      },
      "op": "replace_phrase",
      "reason": "anti_ai套话 CHEN_MO_JI_MIAO → 顿了顿",
      "source_findings": [
       "CHEN_MO_JI_MIAO"
      ]
     }
    ],
    "count": 1
   },
   "message": "success"
  },
  "method": "POST",
  "path": "/api/creative/revision/plan",
  "status": 200
 },
 "03-revision-execute-write": {
  "body": {
   "code": 0,
   "data": {
    "changes_count": 1,
    "log": [
     {
      "action": {
       "args": {
        "original": "顿了顿",
        "replacement": "停了片刻"
       },
       "location": {
        "char_end": 4,
        "char_start": 1,
        "paragraph_idx": 0
       },
       "op": "replace_phrase",
       "reason": "anti_ai套话 CHEN_MO_JI_MIAO → 停了片刻",
       "source_findings": [
        "CHEN_MO_JI_MIAO"
       ]
      },
      "after": "停了片刻",
      "before": "顿了顿",
      "status": "applied"
     },
     {
      "action": {
       "args": {
        "original": "不存在",
        "replacement": "x"
       },
       "location": {
        "char_end": 9999,
        "char_start": 0,
        "paragraph_idx": 1
       },
       "op": "replace_phrase",
       "reason": "越界动作",
       "source_findings": [
        "UNKNOWN"
       ]
      },
      "reason": "invalid span [0, 9999) for len 23",
      "status": "skipped"
     }
    ],
    "original_length": 22,
    "revised_length": 23,
    "revised_text": "他停了片刻，才开口。\r\n\r\n雨水顺着屋檐落下。"
   },
   "message": "success"
  },
  "method": "POST",
  "path": "/api/creative/revision/execute",
  "status": 200
 },
 "04-revision-full-run-agent": {
  "body": {
   "code": 0,
   "data": {
    "actions_count": 1,
    "changes_count": 1,
    "findings_count": 2,
    "log": [
     {
      "action": {
       "args": {
        "original": "顿了顿",
        "replacement": "顿了顿"
       },
       "location": {
        "char_end": 4,
        "char_start": 1,
        "paragraph_idx": 0
       },
       "op": "replace_phrase",
       "reason": "anti_ai套话 CHEN_MO_JI_MIAO → 顿了顿",
       "source_findings": [
        "CHEN_MO_JI_MIAO"
       ]
      },
      "after": "顿了顿",
      "before": "顿了顿",
      "status": "applied"
     }
    ],
    "original_length": 22,
    "revised_length": 22,
    "revised_text": "他顿了顿，才开口。\r\n\r\n雨水顺着屋檐落下。"
   },
   "message": "success"
  },
  "method": "POST",
  "path": "/api/creative/revision/full-run",
  "status": 200
 },
 "05-revision-full-run-findings": {
  "body": {
   "code": 0,
   "data": {
    "actions_count": 1,
    "changes_count": 1,
    "findings_count": 2,
    "log": [
     {
      "action": {
       "args": {
        "original": "顿了顿",
        "replacement": "顿了顿"
       },
       "location": {
        "char_end": 4,
        "char_start": 1,
        "paragraph_idx": 0
       },
       "op": "replace_phrase",
       "reason": "anti_ai套话 CHEN_MO_JI_MIAO → 顿了顿",
       "source_findings": [
        "CHEN_MO_JI_MIAO"
       ]
      },
      "after": "顿了顿",
      "before": "顿了顿",
      "status": "applied"
     }
    ],
    "original_length": 22,
    "revised_length": 22,
    "revised_text": "他顿了顿，才开口。\r\n\r\n雨水顺着屋檐落下。"
   },
   "message": "success"
  },
  "method": "POST",
  "path": "/api/creative/revision/full-run",
  "status": 200
 },
 "06-proseforge-review-hit": {
  "body": {
   "code": 0,
   "data": {
    "chapter_id": "ch295-1",
    "created_at": "2026-10-02T00:00:00",
    "id": 2,
    "logic_holes": [
     {
      "hole": "断剑复生"
     }
    ],
    "novel_id": "990295",
    "poisons": [
     {
      "type": "poison"
     }
    ],
    "review_type": "incremental",
    "style_review": {
     "tone": "冷"
    },
    "summary": "最新报告"
   },
   "success": true
  },
  "method": "GET",
  "path": "/api/creative/proseforge-review/ch295-1",
  "status": 200
 },
 "07-proseforge-review-miss": {
  "body": {
   "code": 0,
   "data": null,
   "message": "该章节尚未审读",
   "success": true
  },
  "method": "GET",
  "path": "/api/creative/proseforge-review/该章节尚未审读",
  "status": 200
 },
 "08-proseforge-review-empty-db": {
  "body": {
   "code": 0,
   "data": null,
   "message": "该章节尚未审读",
   "success": true
  },
  "method": "GET",
  "path": "/api/creative/proseforge-review/ch295-1",
  "status": 200
 },
 "09-all-anomalies-hit": {
  "body": {
   "data": {
    "anomalies": [
     {
      "detail": "2 个合同但只有 1 个提交 — 1 个章节未提交",
      "severity": "warning",
      "source": "story_health",
      "suggestion": "请检查章节合同与提交记录",
      "title": "故事健康度异常"
     },
     {
      "detail": "以下章节有合同但无提交: [2]",
      "severity": "warning",
      "source": "story_health",
      "suggestion": "请检查章节合同与提交记录",
      "title": "故事健康度异常"
     },
     {
      "detail": "在第3章埋设的伏笔尚未回收",
      "severity": "warning",
      "source": "foreshadowing",
      "suggestion": "建议在后续章节中回收此伏笔",
      "title": "伏笔未回收: 玉佩的裂纹"
     },
     {
      "detail": "在第4章埋设的伏笔尚未回收",
      "severity": "warning",
      "source": "foreshadowing",
      "suggestion": "建议在后续章节中回收此伏笔",
      "title": "伏笔未回收: 断剑归鞘"
     }
    ],
    "error_count": 0,
    "score": 80,
    "status": "WARN",
    "total_anomalies": 4,
    "warning_count": 4
   },
   "success": true
  },
  "method": "GET",
  "path": "/api/creative/all-anomalies/990295",
  "status": 200
 },
 "10-all-anomalies-other": {
  "body": {
   "data": {
    "anomalies": [],
    "error_count": 0,
    "score": 100,
    "status": "OK",
    "total_anomalies": 0,
    "warning_count": 0
   },
   "success": true
  },
  "method": "GET",
  "path": "/api/creative/all-anomalies/770295",
  "status": 200
 },
 "11-all-anomalies-empty-db": {
  "body": {
   "data": {
    "anomalies": [],
    "error_count": 0,
    "score": 100,
    "status": "OK",
    "total_anomalies": 0,
    "warning_count": 0
   },
   "success": true
  },
  "method": "GET",
  "path": "/api/creative/all-anomalies/990295",
  "status": 200
 },
 "12-apply-preview-slot": {
  "body": {
   "msg": "预览内容已应用到主表",
   "slot_id": "slot295-new",
   "success": true
  },
  "method": "POST",
  "path": "/api/creative/revision/apply-preview",
  "status": 200
 },
 "13-apply-preview-latest": {
  "body": {
   "msg": "预览内容已应用到主表",
   "slot_id": "slot295-new",
   "success": true
  },
  "method": "POST",
  "path": "/api/creative/revision/apply-preview",
  "status": 200
 },
 "14-apply-preview-missing-slot": {
  "body": {
   "msg": "预览槽位为空或不存在",
   "success": false
  },
  "method": "POST",
  "path": "/api/creative/revision/apply-preview",
  "status": 200
 },
 "15-adapt-empty-body-422": {
  "body": {
   "detail": [
    {
     "input": {},
     "loc": [
      "body",
      "agent_output"
     ],
     "msg": "Field required",
     "type": "missing"
    },
    {
     "input": {},
     "loc": [
      "body",
      "text"
     ],
     "msg": "Field required",
     "type": "missing"
    }
   ]
  },
  "method": "POST",
  "path": "/api/creative/revision/adapt",
  "status": 422
 },
 "16-execute-missing-field-422": {
  "body": {
   "detail": [
    {
     "input": {
      "text": "x"
     },
     "loc": [
      "body",
      "actions"
     ],
     "msg": "Field required",
     "type": "missing"
    }
   ]
  },
  "method": "POST",
  "path": "/api/creative/revision/execute",
  "status": 422
 },
 "17-all-anomalies-bad-param-422": {
  "body": {
   "detail": [
    {
     "input": "not-an-int",
     "loc": [
      "path",
      "novel_id"
     ],
     "msg": "Input should be a valid integer, unable to parse string as an integer",
     "type": "int_parsing"
    }
   ]
  },
  "method": "GET",
  "path": "/api/creative/all-anomalies/not-an-int",
  "status": 422
 },
 "18-unknown-route-404": {
  "body": {
   "detail": "Not Found"
  },
  "method": "GET",
  "path": "/api/creative/revision/does-not-exist",
  "status": 404
 }
}
'''
GOLDEN = json.loads(GOLDEN_JSON)


# ---------------------------------------------------------------
# a：7 处删净（开关归零 + 每处跨度 + 无内联痕迹 + 单调守卫）
# ---------------------------------------------------------------
def _direction_violations(src: str) -> List[str]:
    """方向性谓词：7 处必须直连 CREATIVE，且**不得**再有 B 臂开关/内联痕迹。

    反向验证拿它当标尺：把任一处串改回 pre-S7 形态（if not _CREATIVE_LEGACY_SQL_AB: …），
    它必须点名那个函数。
    """
    tree = ast.parse(src)
    bad: List[str] = []
    seen = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef) and node.name in SLICE_FUNCS:
            seen.add(node.name)
            body = ast.get_source_segment(src, node) or ""
            if ("_svc" in body or "CREATIVE." not in body
                    or "_CREATIVE_LEGACY_SQL_AB" in body
                    or any(marker in body for marker in B_ARM_MARKERS)):
                bad.append(node.name)
    missing = sorted(SLICE_FUNCS - seen)
    if missing:
        bad.append("missing:" + ",".join(missing))
    return bad


def test_a_seven_b_arms_are_gone() -> None:
    """T-309 S7：开关 7 → 0；7 处函数体回归 A-only 短形态。

    删除量（去缩进无关的 difflib，两侧 strip 后比）记在 docs/t309_s7_report.md：
    delete 173 行 / replace 0 / insert 0，2,894 → 2,721 行。本用例守的是它的**结果**：
    行数只许降、每处跨度只许缩、痕迹一个不剩。
    """
    src = Path(creative_api.__file__).read_text(encoding="utf-8")

    assert src.count("if not _CREATIVE_LEGACY_SQL_AB:") == REMAINING_LEGACY_SWITCHES, (
        "S7 之后开关必须归零，实为 " + str(src.count("if not _CREATIVE_LEGACY_SQL_AB:")))
    assert src.count("CREATIVE.") >= DIRECT_CONNECT_SITES_MIN, (
        "直连点只许增不许减（S7 前是 66，实为 " + str(src.count("CREATIVE.")) + "）")
    assert src.count("_creative_svc") == 0, (
        "S8 之后连 getter 的 def 都不许留（实为 " + str(src.count("_creative_svc")) + "）")
    assert src.count("if _svc is not None") == 0, "getter 分支必须归零"
    assert not hasattr(creative_api, "_creative_svc"), "S8 已删的本地解析点又回来了"
    assert not hasattr(creative_api, "_CREATIVE_LEGACY_SQL_AB"), "S8 已删的 A/B 开关又回来了"
    assert "B5 A/B 对照臂" not in src, "A/B 开关的说明注释已随 S8 删除"
    assert len(src.splitlines()) <= MAX_FILE_LINES, (
        "行数只许降（S7 后是 " + str(MAX_FILE_LINES) + "，实为 " + str(len(src.splitlines())) + "）")

    tree = ast.parse(src)
    spans: Dict[str, int] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef) and node.name in SLICE_FUNCS:
            body = ast.get_source_segment(src, node) or ""
            spans[node.name] = node.end_lineno - node.lineno + 1
            assert "_CREATIVE_LEGACY_SQL_AB" not in body, node.name + " 仍有 B 臂开关"
            assert "CREATIVE." in body, node.name + " 没有直连 CREATIVE"
            for marker in B_ARM_MARKERS:
                assert marker not in body, node.name + " 里还有 B 臂痕迹: " + marker
    assert set(spans) == SLICE_FUNCS, "本切片函数集合不符: " + str(sorted(set(spans) ^ SLICE_FUNCS))
    for name, span in spans.items():
        assert span <= MAX_SPAN[name], name + " 行数反而涨了（" + str(span) + " > " + str(MAX_SPAN[name]) + "）"

    assert _direction_violations(src) == [], "本切片还有调用点没直连: " + repr(_direction_violations(src))


def test_a_no_family_left_on_the_getter() -> None:
    """本批之后 creative.py 里没有任何异步端点还挂在 _creative_svc() 上。"""
    src = Path(creative_api.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    leftovers: List[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef):
            body = ast.get_source_segment(src, node) or ""
            if "_svc = _creative_svc()" in body or "if _svc is not None" in body:
                leftovers.append(node.name)
    assert leftovers == [], "还有族挂在 getter 上: " + repr(leftovers)

    assert not hasattr(creative_api, "_creative_svc"), "getter 本体应随 S8 一起删除"


def test_a_switch_is_not_referenced_by_any_endpoint() -> None:
    """开关已归零：任何函数体（不只本切片）都不许再引用它。"""
    src = Path(creative_api.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    carriers = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if "_CREATIVE_LEGACY_SQL_AB" in (ast.get_source_segment(src, node) or ""):
                carriers.append(node.name)
    assert carriers == [], "仍有函数引用 B 臂开关: " + repr(carriers)


# ---------------------------------------------------------------
# b/c：18 例端点 canon 全等（状态码 + 递归形状 + 递归逐值）
# ---------------------------------------------------------------
@pytest.mark.parametrize("case", CASES, ids=CASE_IDS)
def test_b_endpoint_matches_frozen_canon(build_arm, case) -> None:
    name, method, path, body, params, seeded = case
    arm = build_arm("canon", seeded=seeded)
    resp = arm.request(method, path, json_body=body, params=params)
    assert_canon(name, resp, GOLDEN[name])


def test_b_adapt_payload_keeps_all_finding_keys(build_arm) -> None:
    """字段来源核对（§27.13 voice count 教训）：服务侧组装版必须给全 Finding 的 11 个键。

    S7 之前这条只能跟 B 臂端点内联版对打；现在 B 臂没了，标尺换成冻结 canon + 键集合。
    """
    arm = build_arm("adapt_keys")
    data = assert_canon("revision/adapt",
                        arm.request("POST", "/api/creative/revision/adapt", ADAPT_BODY),
                        GOLDEN["01-revision-adapt"])["data"]
    assert data["count"] == len(data["findings"]) == 2
    assert set(data["findings"][0]) == set(ADAPTED_FINDINGS[0]), sorted(data["findings"][0])
    assert _diff(data["findings"], ADAPTED_FINDINGS) == [], "adapt 字段值偏离期望"


def test_b_execute_lands_revision_snapshot(build_arm) -> None:
    """写族：改写成功后 pf_chapter_versions 落一条 source=revision 的快照（else 之后的共用语句）。"""
    arm = build_arm("execute_write")
    baseline = _snapshot(arm.db_path)
    body = assert_canon("revision/execute",
                        arm.request("POST", "/api/creative/revision/execute", EXECUTE_WRITE_BODY),
                        GOLDEN["03-revision-execute-write"])["data"]
    assert body["changes_count"] == 1, "命中一条、越界一条 ⇒ applied 只有 1"
    assert [entry["status"] for entry in body["log"]] == ["applied", "skipped"]
    assert body["revised_text"].startswith("他停了片刻"), body["revised_text"][:40]

    rows = arm.rows("SELECT novel_id, chapter_id, version_no, source, revision_id, content"
                    " FROM pf_chapter_versions")
    assert len(rows) == 1, "快照没落库: " + repr(rows)
    assert rows[0]["source"] == "revision"
    assert rows[0]["chapter_id"] == CHAPTER_ID
    assert rows[0]["revision_id"] == "rev-309"
    assert rows[0]["content"] == body["revised_text"], "快照正文与响应不一致"
    _restore(arm.db_path)
    assert _snapshot(arm.db_path) == baseline, "清理后没回到 baseline"


def test_c_apply_preview_lands_and_clears_slot(build_arm) -> None:
    """写族：预览槽位内容写入 chapters，槽位标记 applied 且清空 content。"""
    arm = build_arm("apply_write")
    baseline = _snapshot(arm.db_path)
    body = assert_canon("revision/apply-preview",
                        arm.request("POST", APPLY_PATH, params=APPLY_PARAMS),
                        GOLDEN["12-apply-preview-slot"])
    assert body["success"] is True
    assert body["slot_id"] == SLOT_ID, "slot_id 精确匹配失效"

    chapter = arm.rows("SELECT content FROM chapters WHERE id=?", (CHAPTER_ID,))[0]
    assert chapter["content"] == CHAPTER_NEW_CONTENT, "chapters 没落库"
    slots = {r["slot_id"]: r for r in arm.rows("SELECT * FROM pf_workspace_slots")}
    assert slots[SLOT_ID]["status"] == "applied"
    assert slots[SLOT_ID]["content"] is None
    assert slots[OLDER_SLOT_ID]["status"] == "preview", "另一个预览槽位不该被动"
    assert slots[OLDER_SLOT_ID]["content"] == OLDER_SLOT_CONTENT
    assert slots["slot295-applied"]["status"] == "applied", "已应用槽位不该被动"
    _restore(arm.db_path)
    assert _snapshot(arm.db_path) == baseline, "清理后没回到 baseline"


def test_c_apply_preview_latest_slot_when_slot_id_empty(build_arm) -> None:
    """slot 缺省取最新 preview 边界保留：created_at 更新的 SLOT_ID，不是旧槽位。"""
    arm = build_arm("apply_latest")
    body = assert_canon("revision/apply-preview/latest",
                        arm.request("POST", APPLY_PATH, params=APPLY_LATEST_PARAMS),
                        GOLDEN["13-apply-preview-latest"])
    assert body["slot_id"] == SLOT_ID
    assert arm.rows("SELECT content FROM chapters WHERE id=?", (CHAPTER_ID,))[0]["content"] \
        == CHAPTER_NEW_CONTENT
    assert arm.rows("SELECT content FROM pf_workspace_slots WHERE slot_id=?", (OLDER_SLOT_ID,))[0]["content"] \
        == OLDER_SLOT_CONTENT


# ---------------------------------------------------------------
# d：else 形态专项（execute_revision / get_all_anomalies）
# ---------------------------------------------------------------
def _func_node(src: str, name: str):
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef) and node.name == name:
            return node, ast.get_source_segment(src, node) or ""
    raise AssertionError("找不到函数 " + name)


def test_d_else_form_is_gone_in_both_specials() -> None:
    """源码/AST：这两处函数体（含嵌套）不再有任何 else 分支。

    S6 交回：execute_revision 是 else: 形态（orelse=7），get_all_anomalies 也是
    （orelse=2，且开关嵌在 try: 里、按「函数体直接层找 If」只能找到 6 处）。
    """
    src = Path(creative_api.__file__).read_text(encoding="utf-8")
    for name in ("execute_revision", "get_all_anomalies"):
        node, body = _func_node(src, name)
        orelse = [n for n in ast.walk(node) if isinstance(n, ast.If) and n.orelse]
        assert orelse == [], name + " 仍有 else 分支"
        assert "else:" not in body, name + " 源码里还有 else:, 行: " + repr(
            [line.strip() for line in body.splitlines() if line.strip().startswith("else:")])


def test_d_shared_statements_after_else_still_present() -> None:
    """else 之后的共用语句必须仍在（删到「函数尾」模板会把它们一起删掉）。"""
    src = Path(creative_api.__file__).read_text(encoding="utf-8")
    _, exec_body = _func_node(src, "execute_revision")
    assert "chapter_versions.record_revision_snapshot(" in exec_body, "版本快照调用被删了"
    assert "req.revision_id or """ in exec_body, "快照入参被截断"
    assert exec_body.count("return {") == 1, "execute_revision 的返回点数量异常"

    _, ano_body = _func_node(src, "get_all_anomalies")
    node, _ = _func_node(src, "get_all_anomalies")
    tries = [n for n in ast.walk(node) if isinstance(n, ast.Try)]
    assert len(tries) == 1, "get_all_anomalies 的 try 丢了"
    assert len(tries[0].handlers) == 1, "get_all_anomalies 的 except 丢了"
    assert [type(n).__name__ for n in node.body].count("Try") == 1, "try 不在函数直接层"
    assert "异常聚合失败" in ano_body, "兜底分支文案变了"
    assert 'return {"success": True, "data": result}' in ano_body, "try 里的正常返回没了"


def test_d_execute_shared_logic_result_shows_up_in_db(build_arm) -> None:
    """行为断言：else 之后那条共用逻辑的结果仍出现在副作用里（不是只看源码）。"""
    arm = build_arm("shared_behaviour")
    body = assert_canon("revision/execute",
                        arm.request("POST", "/api/creative/revision/execute", EXECUTE_WRITE_BODY),
                        GOLDEN["03-revision-execute-write"])["data"]
    versions = arm.rows("SELECT source, chapter_id, revision_id, content FROM pf_chapter_versions")
    assert len(versions) == 1, "共用语句（版本快照）没跑: " + repr(versions)
    assert versions[0]["source"] == "revision"
    assert versions[0]["content"] == body["revised_text"]
    _restore(arm.db_path)


def test_d_anomalies_try_still_swallows_exception(build_arm) -> None:
    """行为断言：服务方法抛异常时，try/except 仍兜住（不是 500，也不吞成成功）。"""
    arm = build_arm("ano_boom")
    original = creative_api.CREATIVE
    try:
        creative_api.CREATIVE = _BoomCreative("all_anomalies")
        resp = arm.request("GET", "/api/creative/all-anomalies/" + str(NOVEL_ID))
    finally:
        creative_api.CREATIVE = original
    assert resp.status_code == 200, "异常没被兜住（抛成了 500）"
    body = resp.json()
    assert body["success"] is False
    assert body["data"] is None
    assert body["msg"].startswith("异常聚合失败"), body["msg"]
    assert _diff(body, GOLDEN["09-all-anomalies-hit"]["body"]), "canon 判据没红"


# ---------------------------------------------------------------
# e：方向性断言（记账代理 + get_db 探针 + 开关失活）
# ---------------------------------------------------------------
def _hit_all_seven(arm: _Arm) -> List[str]:
    names = []
    for name, method, path, body, params, _seeded in CASES:
        if name[:2] not in {"01", "02", "03", "04", "06", "09", "12"}:
            continue
        assert arm.request(method, path, json_body=body, params=params).status_code == 200, name
        names.append(name)
    return names


def test_e_direction_all_seven_hit_the_service(build_arm) -> None:
    """反向验证的抓手：只做 canon 比对看不出调用点被改回内联写。"""
    spy = _SpyCreative()
    db_calls = [0]
    arm = build_arm("spy", spy=spy, db_calls=db_calls)
    hit = _hit_all_seven(arm)
    assert len(hit) == 7, "七个端点没打全: " + repr(hit)
    missing = SLICE_SERVICE_METHODS - set(spy.calls)
    assert not missing, "没有直连这些 CREATIVE 方法（调用点被改回内联写了？）: " + str(sorted(missing))
    assert db_calls[0] == 0, "不许再走 creative_api.get_db（那是 B 臂的开库入口）"


PRIMARY_CASE_NAMES = [
    "01-revision-adapt", "02-revision-plan", "03-revision-execute-write",
    "04-revision-full-run-agent", "06-proseforge-review-hit",
    "09-all-anomalies-hit", "12-apply-preview-slot",
]


@pytest.mark.parametrize("name", PRIMARY_CASE_NAMES)
def test_e_switch_value_is_inert(build_arm, name) -> None:
    """开关已不存在：「sql_switch=True」也置不进去，输出仍必须与 canon 全等。

    S7 之前这条是「B 臂必须真的走内联 SQL」；S8 把开关对象本身删掉之后，更强的形态是
    「连能置位的对象都没有」—— 构建器里那两条 hasattr 反向断言就是证据，这里继续钉输出。
    """
    case = next(c for c in CASES if c[0] == name)
    _name, method, path, body, params, seeded = case
    arm = build_arm("inert", seeded=seeded, sql_switch=True)
    resp = arm.request(method, path, json_body=body, params=params)
    assert_canon(name + "/switch=True", resp, GOLDEN[name])


# ---------------------------------------------------------------
# f：反向验证（A 臂换 raise ⇒ canon 必红；复原后源码 sha256 一致）
# ---------------------------------------------------------------
def test_f_reverse_raise_turns_canon_red_and_source_is_untouched(build_arm) -> None:
    """把 A 臂换成 raise RuntimeError：至少 2 族各红一次；复原后源码字节不变。"""
    src_path = Path(creative_api.__file__)
    sha_before = hashlib.sha256(src_path.read_bytes()).hexdigest()
    arm = build_arm("reverse")
    original = creative_api.CREATIVE
    try:
        # 族 1：revision/adapt —— 端点没有 try，异常直接抛（TestClient 默认向上抛）
        creative_api.CREATIVE = _BoomCreative("revision_adapt")
        with pytest.raises(RuntimeError):
            arm.request("POST", "/api/creative/revision/adapt", ADAPT_BODY)

        # 族 2：revision/plan —— 同上，证明不是只有一族敏感
        creative_api.CREATIVE = _BoomCreative("revision_plan")
        with pytest.raises(RuntimeError):
            arm.request("POST", "/api/creative/revision/plan", PLAN_BODY)

        # 族 3：all-anomalies —— 有 try/except 兜底，红法是 success=false + canon 不等
        creative_api.CREATIVE = _BoomCreative("all_anomalies")
        ano = arm.request("GET", "/api/creative/all-anomalies/" + str(NOVEL_ID)).json()
        assert _diff(ano, GOLDEN["09-all-anomalies-hit"]["body"]), "canon 判据没红"

        # 族 4：apply-preview（写端点）—— A 臂没有 try/except（S6 起就如此，本批不改形态），
        # 所以它的红法是「异常穿出端点」= 500，而不是 B 臂那条 success=false。
        creative_api.CREATIVE = _BoomCreative("apply_preview_slot")
        with pytest.raises(RuntimeError):
            arm.request("POST", APPLY_PATH, params=APPLY_PARAMS)
    finally:
        creative_api.CREATIVE = original

    # 复原：canon 重新全等，且源码一个字节都没被这些反向验证动过
    assert_canon("reverse-restored",
                 arm.request("POST", "/api/creative/revision/adapt", ADAPT_BODY),
                 GOLDEN["01-revision-adapt"])
    assert hashlib.sha256(src_path.read_bytes()).hexdigest() == sha_before, \
        "反向验证改动了 creative.py 源文件"


def test_f_reverse_source_splice_is_named_by_direction_predicate() -> None:
    """反向验证的源码形态：把 adapt 串改回 pre-S7 的 B 臂开关，谓词必须点名它。"""
    src = Path(creative_api.__file__).read_text(encoding="utf-8")
    assert _direction_violations(src) == []

    a_only = (
        '    return {"code": 0, "message": "success", "data": CREATIVE.revision_adapt(\n'
        '        req.agent_output, req.text\n'
        '    )}\n'
    )
    assert src.count(a_only) == 1, "adapt 的 A-only 源文本变了"
    reverted = src.replace(
        a_only,
        '    if not _CREATIVE_LEGACY_SQL_AB:\n'
        '        return {"code": 0, "message": "success", "data": CREATIVE.revision_adapt(\n'
        '            req.agent_output, req.text\n'
        '        )}\n'
        '    # B 臂（反向验证注入）\n',
    )
    assert reverted != src, "串改没落地（源文本变了？）"
    assert _direction_violations(reverted) == ["adapt_revision_findings"], _direction_violations(reverted)


# ---------------------------------------------------------------
# g：LLM 炸弹（本批 0 次模型调用）
# ---------------------------------------------------------------
def test_g_llm_is_never_reached(build_arm, llm_bombs) -> None:
    arm = build_arm("llm")
    _hit_all_seven(arm)
    assert llm_bombs == [], "本批不该有任何模型调用，实际: " + repr(llm_bombs)


# ---------------------------------------------------------------
# h：canon 判据的灵敏度（嵌套值 / 嵌套键 漂移都必须红）
# ---------------------------------------------------------------
def test_h_canon_catches_nested_value_drift(build_arm) -> None:
    """只改嵌套一层里的字段值（findings[0].message）⇒ 必须红。"""
    arm = build_arm("drift_value")
    golden = GOLDEN["01-revision-adapt"]
    good = arm.request("POST", "/api/creative/revision/adapt", ADAPT_BODY)
    drifted = json.loads(json.dumps(good.json()))
    drifted["data"]["findings"][0]["message"] += "（改）"
    with pytest.raises(AssertionError):
        assert_canon("drift-nested", _StubResponse(drifted), golden)


def test_h_canon_catches_nested_key_drift(build_arm) -> None:
    """只删嵌套里一个键（findings[1].severity）⇒ 形状检查必须红（字段静默丢失会被抓）。"""
    arm = build_arm("drift_key")
    golden = GOLDEN["01-revision-adapt"]
    good = arm.request("POST", "/api/creative/revision/adapt", ADAPT_BODY)
    drifted = json.loads(json.dumps(good.json()))
    drifted["data"]["findings"][1].pop("severity", None)
    with pytest.raises(AssertionError):
        assert_canon("drift-key", _StubResponse(drifted), golden)


def test_h_canon_catches_status_drift(build_arm) -> None:
    """状态码漂移也必须红（422/404 边界不许被静默放宽）。"""
    arm = build_arm("drift_status")
    good = arm.request("GET", "/api/creative/all-anomalies/not-an-int")
    drifted = json.loads(json.dumps(good.json()))
    with pytest.raises(AssertionError):
        assert_canon("drift-status", _StubResponse({**drifted, "__status__": 200}),
                     GOLDEN["17-all-anomalies-bad-param-422"])


# ---------------------------------------------------------------
# 空库探针（两处读端点 + 一处写端点）
# ---------------------------------------------------------------
def test_i_empty_db_probe(build_arm) -> None:
    """空库：只读被 patch 的 DATABASE_PATH，指到空库必须同时变空。"""
    arm = build_arm("empty", seeded=False)
    assert_canon("empty/review",
                 arm.request("GET", "/api/creative/proseforge-review/" + CHAPTER_ID),
                 GOLDEN["08-proseforge-review-empty-db"])
    assert_canon("empty/anomalies",
                 arm.request("GET", "/api/creative/all-anomalies/" + str(NOVEL_ID)),
                 GOLDEN["11-all-anomalies-empty-db"])
    applied = arm.request("POST", APPLY_PATH, params=APPLY_PARAMS).json()
    assert applied["success"] is False
    assert applied["msg"] == "预览槽位为空或不存在", applied

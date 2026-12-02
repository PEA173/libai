"""T-306（B5 收尾 S6）：creative 域 story 弧线 6 处 + pipeline 2 处的 B 臂删净 —— A-only 收口。

前六批（T-283 / T-287 / T-288 / T-289 / T-291 / T-294）把本域各处「_svc = _creative_svc();
if _svc is not None: … else 内联」改成直连 app.services.creative_local.CREATIVE，并把内联实现
留在 _CREATIVE_LEGACY_SQL_AB 后面当 B 臂。S6 把本切片 8 处的 B 臂整段删掉：

- 弧线 6：run_arc_check / check_physical_continuity / check_emotional_continuity /
  check_item_continuity / check_promise_alignment / check_thread_dormancy；
- pipeline 2：run_pipeline_review / run_unified_pipeline。

同一刀删掉零引用孤儿 _safe_row_to_dict（S5 实测：唯一调用点是已删的 _safe_rows_to_dicts，
count 从 2 降到 1 = 只剩 def）。

B 臂没了，A/B 对冲没有第二臂可对 ⇒ 本文件的强度改由三条腿撑住，一条都不许降
-----------------------------------------------------------------------------
1. **递归冻结**：每个端点的整份响应体（信封 + data + 嵌套 findings[] 里每一项）冻结成显式
   Python 字面量；_shape() 逐路径比「键 + 类型」、_diff() 逐路径比值 —— 不是只比顶层键。
   arc_check 返回四层（status/counts/findings[].{type,severity,character,chapters,message}），
   只比顶层键会漏掉整个 findings 数组的漂移。
2. **方向抓手换成记账代理**：弧线 B 臂曾写 ArcChecker(DATA_DIR/'novel.db')，与 A 臂一样直连磁盘，
   「开库形态即方向」那套抓手本来就失效；B 臂删掉后 patch DATA_DIR/ArcChecker 也失去对象。
   方向改由 CREATIVE 记账代理见证：A 臂必须摸到 6 个弧线服务方法，且一条都不许走
   creative_api.get_db()（命中 0 次）。反向验证把任一处串改回 pre-S6 形态，谓词必须点名。
3. **pipeline 的 LLM 最小桩**：B 臂的桩随 B 臂一并删（桩留着没用，「两臂各调 N 次」这类断言
   也失去意义）；A 臂本来就调 LLM，所以保留一个最小桩证明 A 臂真走 LLM（断言被调用 > 0 次），
   llm_helper.call_llm 上的网关炸弹仍保留且必须 0 次触发。

门
--
a 8 处删净（开关 15→7、无 ArcChecker / DATA_DIR / run_agent_review / run_pipeline 残留）；
  孤儿 _safe_row_to_dict 必须「不存在」，不是「保留」；
b 弧线 6 端点 + 3 个变体（check_types 过滤 / min_chapter 切空 / 另一本小说 / 空库）递归冻结；
c pipeline review / run-unified 递归冻结（LLM 已桩住）+ 裸 dict 默认值不许改；
d 方向：记账代理 6 个弧线方法全被调到、get_db() 命中 0；
e 本批 8 处全是读族：无 INSERT/UPDATE/DELETE/commit，业务表行数与表集合不变；
f 灵敏度：删一条 finding / 改嵌套值 / 删嵌套键 三种漂移都必须让冻结报红。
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

NOVEL_ID = 990294
OTHER_NOVEL_ID = 770294

#: 本切片 8 处（S6 已删净 B 臂）
SLICE_FUNCS = frozenset({
    "run_arc_check", "check_physical_continuity", "check_emotional_continuity",
    "check_item_continuity", "check_promise_alignment", "check_thread_dormancy",
    "run_pipeline_review", "run_unified_pipeline",
})

#: 第 7 批（S7）仍在 getter/B 臂上的族：revision 4 + proseforge/anomalies 3
NEXT_BATCH_FUNCS = frozenset({
    "adapt_revision_findings", "plan_revision", "execute_revision", "full_revision_run",
    "get_chapter_review_report", "get_all_anomalies", "apply_preview_slot",
})

ARC_ENDPOINTS = (
    ("/api/creative/story/arc-check", 6),
    ("/api/creative/story/arc-check/physical", 1),
    ("/api/creative/story/arc-check/emotional", 1),
    ("/api/creative/story/arc-check/items", 1),
    ("/api/creative/story/arc-check/promises", 2),
    ("/api/creative/story/arc-check/threads", 1),
)

#: 记账代理上必须被摸到的服务方法
ARC_SERVICE_METHODS = frozenset({
    "arc_check", "arc_physical", "arc_emotional", "arc_items", "arc_promises", "arc_threads",
})
PIPELINE_SERVICE_METHODS = frozenset({"pipeline_review", "pipeline_run_unified"})

# ---------------------------------------------------------------
# fixture：novel.db（弧线引擎直连 paths.DATA_DIR / novel.db）
# ---------------------------------------------------------------
NOVEL_SCHEMA = """
CREATE TABLE novels (id INTEGER PRIMARY KEY, title TEXT);
CREATE TABLE characters (id INTEGER PRIMARY KEY, novel_id INTEGER, name TEXT);
CREATE TABLE arc_character_states (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id INTEGER NOT NULL,
    character_id INTEGER NOT NULL,
    chapter_no INTEGER NOT NULL,
    physical_state TEXT DEFAULT '',
    emotional_state TEXT DEFAULT '',
    arc_progress TEXT DEFAULT '',
    key_decisions TEXT DEFAULT '[]',
    active_relationships TEXT DEFAULT '[]',
    UNIQUE(novel_id, character_id, chapter_no)
);
CREATE TABLE arc_alignments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id INTEGER NOT NULL,
    promise_id INTEGER,
    thread_id INTEGER,
    chapter_no INTEGER NOT NULL,
    alignment_type TEXT NOT NULL,
    context_field TEXT DEFAULT '',
    context_value TEXT DEFAULT '',
    notes TEXT DEFAULT '',
    created_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE chapter_contexts (novel_id INTEGER, chapter_no INTEGER, active_items TEXT);
CREATE TABLE reader_promises (
    id INTEGER PRIMARY KEY, novel_id INTEGER, promise_title TEXT, promise_detail TEXT,
    introduced_chapter INTEGER, payoff_chapter INTEGER, status TEXT, expected_payoff_range TEXT
);
CREATE TABLE plot_threads (
    id INTEGER PRIMARY KEY, novel_id INTEGER, title TEXT, introduced_chapter INTEGER,
    status TEXT, content TEXT
);
"""

BUSINESS_TABLES = ("novels", "characters", "chapter_contexts", "reader_promises", "plot_threads")


def _seed_novel_db(db_path: Path, *, seeded: bool = True) -> None:
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(NOVEL_SCHEMA)
        if not seeded:
            conn.commit()
            return
        conn.executemany("INSERT INTO novels (id, title) VALUES (?,?)",
                         [(NOVEL_ID, "雨夜"), (OTHER_NOVEL_ID, "无关小说")])
        conn.executemany("INSERT INTO characters (id, novel_id, name) VALUES (?,?,?)",
                         [(1, NOVEL_ID, "甲"), (2, NOVEL_ID, "乙"), (3, OTHER_NOVEL_ID, "丙")])
        conn.executemany(
            "INSERT INTO arc_character_states"
            " (novel_id, character_id, chapter_no, physical_state, emotional_state)"
            " VALUES (?,?,?,?,?)",
            [
                # 甲：ch1 重伤 → ch2 健康（相邻章无恢复过程）⇒ critical physical_break
                (NOVEL_ID, 1, 1, "重伤", ""),
                (NOVEL_ID, 1, 2, "健康", ""),
                # 乙：愤怒(8) → 喜悦(2)，相邻章、强度差 6 ⇒ warning emotional_swing
                (NOVEL_ID, 2, 1, "", json.dumps({"state": "愤怒", "intensity": 8}, ensure_ascii=False)),
                (NOVEL_ID, 2, 2, "", json.dumps({"state": "喜悦", "intensity": 2}, ensure_ascii=False)),
                # 隔离性：另一本小说的断层不许出现在本小说的报告里
                (OTHER_NOVEL_ID, 3, 1, "重伤", ""),
                (OTHER_NOVEL_ID, 3, 3, "健康", ""),
            ],
        )
        conn.executemany(
            "INSERT INTO chapter_contexts (novel_id, chapter_no, active_items) VALUES (?,?,?)",
            [
                (NOVEL_ID, 1, json.dumps(["玉佩", "长剑"], ensure_ascii=False)),
                (NOVEL_ID, 15, json.dumps(["玉佩"], ensure_ascii=False)),
                (OTHER_NOVEL_ID, 1, json.dumps(["孤剑"], ensure_ascii=False)),
            ],
        )
        conn.executemany(
            "INSERT INTO reader_promises (id, novel_id, promise_title, promise_detail,"
            " introduced_chapter, payoff_chapter, status, expected_payoff_range)"
            " VALUES (?,?,?,?,?,?,?,?)",
            [
                # open + 预期 5-10 章，实际写到 15 章 ⇒ 逾期 5 ⇒ warning + 无对齐 ⇒ info
                (101, NOVEL_ID, "玉佩的裂纹", "", 1, None, "open", "5-10"),
                # 非 open 一律不许进报告
                (102, NOVEL_ID, "已兑现的旧账", "", 1, None, "resolved", "5-10"),
            ],
        )
        conn.executemany(
            "INSERT INTO plot_threads (id, novel_id, title, introduced_chapter, status, content)"
            " VALUES (?,?,?,?,?,?)",
            [
                # active、最后推进=提出章 1，实际写到 15 ⇒ gap 14 ⇒ warning thread_dormant
                (201, NOVEL_ID, "身世之谜", 1, "active", ""),
                (202, NOVEL_ID, "已收束的支线", 1, "closed", ""),
            ],
        )
        # 对齐表：只放另一本小说的行（本小说保持 0 ⇒ promise_unaligned 成立）
        conn.execute(
            "INSERT INTO arc_alignments (novel_id, promise_id, thread_id, chapter_no, alignment_type)"
            " VALUES (?,?,?,?,?)",
            (OTHER_NOVEL_ID, 999, None, 90, "fulfillment"),
        )
        conn.commit()
    finally:
        conn.close()


def _table_rows(db_path: Path, table: str) -> List[dict]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM " + table).fetchall()]
    finally:
        conn.close()


def _table_names(db_path: Path) -> List[str]:
    conn = sqlite3.connect(db_path)
    try:
        return sorted(r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall())
    finally:
        conn.close()


# ---------------------------------------------------------------
# fixture：LLM 最小桩（A 臂的 pipeline 两处真的会调模型）
# ---------------------------------------------------------------
AGENT_LLM_JSON = json.dumps(
    {
        "score": 88,
        "overall_score": 88,
        "status": "WARNING",
        "findings": [
            {"level": "warning", "message": "第 3 段转场过快", "evidence": "他推门而入", "suggestion": "补一句过渡"}
        ],
        "must_fix": [{"agent": "continuity", "message": "转场过快", "suggestion": "补过渡"}],
        "should_fix": [{"agent": "prose", "message": "句长偏匀", "suggestion": "错落句长"}],
        "summary": "整体可用，需修一处转场。",
    },
    ensure_ascii=False,
)

AGENT_MODULES = (
    "continuity", "character", "prose", "plot", "reader", "detail", "chief_editor",
)


class _LlmStub:
    """最小桩的记账：调用次数 + 网关炸弹命中次数。"""

    def __init__(self) -> None:
        self.calls: List[dict] = []
        self.boom_hits = 0


@pytest.fixture
def llm_stub(monkeypatch):
    """只证明 A 臂真走 LLM，外加一枚网关炸弹（S6 起不再有两臂计数）。"""
    import importlib

    import app.core.llm_helper as llm_helper

    stub = _LlmStub()

    async def _fake_call_llm(*, messages, **_kwargs):
        stub.calls.append({"messages": messages})
        return AGENT_LLM_JSON

    async def _boom(*_args, **_kwargs):
        stub.boom_hits += 1
        raise AssertionError("LLM 网关被真调用：A 臂的模型调用必须走桩")

    for name in AGENT_MODULES:
        module = importlib.import_module("app.services.proseforge.agents." + name)
        monkeypatch.setattr(module, "call_llm", _fake_call_llm)
    monkeypatch.setattr(llm_helper, "call_llm", _boom)
    return stub


# ---------------------------------------------------------------
# 记账代理 + 方向炸弹 + 单臂
# ---------------------------------------------------------------
class _SpyCreative:
    """CREATIVE 的记账代理：转发真身，同时记下被调到的服务方法名（S6 的方向抓手）。"""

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


class _DbBomb:
    """creative_api.get_db() 的炸弹：这 8 处都不许再走内联 SQL 连接。"""

    def __init__(self) -> None:
        self.hits = 0

    async def __call__(self, *_args: Any, **_kwargs: Any):
        self.hits += 1
        raise AssertionError("creative_api.get_db() 被调到：这 8 处必须直连 CREATIVE")


class _Arm:
    """一条臂（S6 只剩 A 臂）：独立 novel.db + 独立 TestClient + 记账代理。"""

    def __init__(self, client, db_path, spy, db_bomb) -> None:
        self.client = client
        self.db_path = db_path
        self.spy = spy
        self.db_bomb = db_bomb

    def request(self, method: str, path: str, json_body: Optional[dict] = None):
        if method == "POST":
            return self.client.post(path, json=json_body)
        return self.client.get(path)


@pytest.fixture
def build_arm(tmp_path, llm_stub, monkeypatch):
    counters: Dict[str, int] = {}

    def _build(name: str = "a", *, seeded: bool = True) -> _Arm:
        counters[name] = counters.get(name, 0) + 1
        data_dir = tmp_path / ("data_" + name + str(counters[name]))
        data_dir.mkdir()
        db_path = data_dir / "novel.db"
        _seed_novel_db(db_path, seeded=seeded)

        spy = _SpyCreative()
        db_bomb = _DbBomb()
        monkeypatch.setattr(paths, "DATA_DIR", data_dir)
        monkeypatch.setattr(creative_api, "CREATIVE", spy)
        monkeypatch.setattr(creative_api, "get_db", db_bomb)

        app = FastAPI()
        app.include_router(creative_api.router, prefix="/api")
        return _Arm(TestClient(app), db_path, spy, db_bomb)

    return _build


# ---------------------------------------------------------------
# 冻结核心：递归形状（每个嵌套路径 + 类型）+ 递归值
# ---------------------------------------------------------------
def _shape(obj: Any, prefix: str = "") -> List[tuple]:
    """递归收集 (路径, 类型名)：嵌套 findings[] 里每一项也各自占一行，比顶层键强。"""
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
    """递归逐字段比对（b 是冻结的显式期望），返回差异路径清单（空 = 完全相等）。"""
    if type(a) is not type(b):
        return [prefix + ": 类型 " + type(a).__name__ + " != " + type(b).__name__]
    if isinstance(a, dict):
        out: List[str] = []
        for key in sorted(set(a) | set(b)):
            if key not in a:
                out.append(prefix + "." + key + ": 实际缺失（冻结值里有）")
            elif key not in b:
                out.append(prefix + "." + key + ": 实际多出（冻结值里没有）")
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


def assert_frozen(tag: str, resp, key: str, *, expect_findings: Optional[int] = None) -> dict:
    """整份响应体对 FROZEN[key] 做递归冻结比对（键 + 类型 + 值，三层都锁）。"""
    assert resp.status_code == 200, (
        tag + ": 期望 200，实际 " + str(resp.status_code) + " :: " + resp.text[:400])
    body = resp.json()
    frozen = FROZEN[key]

    shape_got, shape_exp = set(_shape(body)), set(_shape(frozen))
    assert shape_got == shape_exp, (
        tag + ": 递归形状（每个嵌套路径 + 类型）不一致: "
        + repr(sorted(shape_got ^ shape_exp)[:12]))

    diffs = _diff(body, frozen)
    assert not diffs, tag + ": 逐字段与冻结值不相等 " + repr(diffs[:12])

    if expect_findings is not None:
        data = body.get("data")
        if isinstance(data, list):
            # 五个单检查端点直接把 findings 列表当 data
            assert len(data) == expect_findings, (
                tag + ": finding 条数 " + str(len(data)) + " 期望 " + str(expect_findings))
        else:
            assert isinstance(data, dict), tag + ": data 既不是对象也不是列表: " + repr(type(data))
            assert len(data["findings"]) == expect_findings, (
                tag + ": findings 条数 " + str(len(data["findings"])) + " 期望 " + str(expect_findings))
    return body


class _StubResponse:
    """把一份（可能被改坏的）响应体包装成和 TestClient 响应同形的对象，供灵敏度用例喂给冻结。"""

    def __init__(self, body: dict) -> None:
        self._body = dict(body)
        self.status_code = self._body.pop("__status__", 200)
        self.text = json.dumps(self._body, ensure_ascii=False)

    def json(self) -> dict:
        return self._body


# ---------------------------------------------------------------
# 冻结值：S6 删 B 臂前最后一个 A/B 全绿版本的整份响应体（逐字段显式字面量）
# ---------------------------------------------------------------
FROZEN: Dict[str, Any] = {'arc_check': {'code': 0,
               'message': 'success',
               'data': {'status': 'CRITICAL',
                        'total_findings': 6,
                        'critical': 1,
                        'warnings': 4,
                        'infos': 1,
                        'findings': [{'type': 'physical_break',
                                      'severity': 'critical',
                                      'character': '甲',
                                      'chapters': [1, 2],
                                      'message': '第1章重伤 → 第2章健康，相邻章无恢复过程'},
                                     {'type': 'emotional_swing',
                                      'severity': 'warning',
                                      'character': '乙',
                                      'chapters': [1, 2],
                                      'message': '第1章愤怒(强度8) → 第2章喜悦(强度2)，情绪转变急促'},
                                     {'type': 'item_void',
                                      'severity': 'warning',
                                      'item': '玉佩',
                                      'chapters': [1, 15],
                                      'message': '「玉佩」第1章出现后消失14章，第15章再现'},
                                     {'type': 'promise_overdue',
                                      'severity': 'warning',
                                      'promise_id': 101,
                                      'promise_title': '玉佩的裂纹',
                                      'message': '承诺「玉佩的裂纹」第1章提出，应于第10章前兑现，已逾期5章'},
                                     {'type': 'promise_unaligned',
                                      'severity': 'info',
                                      'promise_id': 101,
                                      'promise_title': '玉佩的裂纹',
                                      'message': '承诺「玉佩的裂纹」无对齐记录，未确认文本中已体现'},
                                     {'type': 'thread_dormant',
                                      'severity': 'warning',
                                      'thread_id': 201,
                                      'thread_title': '身世之谜',
                                      'message': '线索「身世之谜」活跃但已14章无推进（最后:第1章）'}]}},
 'arc_check_filtered': {'code': 0,
                        'message': 'success',
                        'data': {'status': 'CRITICAL',
                                 'total_findings': 2,
                                 'critical': 1,
                                 'warnings': 1,
                                 'infos': 0,
                                 'findings': [{'type': 'physical_break',
                                               'severity': 'critical',
                                               'character': '甲',
                                               'chapters': [1, 2],
                                               'message': '第1章重伤 → 第2章健康，相邻章无恢复过程'},
                                              {'type': 'item_void',
                                               'severity': 'warning',
                                               'item': '玉佩',
                                               'chapters': [1, 15],
                                               'message': '「玉佩」第1章出现后消失14章，第15章再现'}]}},
 'physical': {'code': 0,
              'message': 'success',
              'data': [{'type': 'physical_break',
                        'severity': 'critical',
                        'character': '甲',
                        'chapters': [1, 2],
                        'message': '第1章重伤 → 第2章健康，相邻章无恢复过程'}]},
 'emotional': {'code': 0,
               'message': 'success',
               'data': [{'type': 'emotional_swing',
                         'severity': 'warning',
                         'character': '乙',
                         'chapters': [1, 2],
                         'message': '第1章愤怒(强度8) → 第2章喜悦(强度2)，情绪转变急促'}]},
 'items': {'code': 0,
           'message': 'success',
           'data': [{'type': 'item_void',
                     'severity': 'warning',
                     'item': '玉佩',
                     'chapters': [1, 15],
                     'message': '「玉佩」第1章出现后消失14章，第15章再现'}]},
 'promises': {'code': 0,
              'message': 'success',
              'data': [{'type': 'promise_overdue',
                        'severity': 'warning',
                        'promise_id': 101,
                        'promise_title': '玉佩的裂纹',
                        'message': '承诺「玉佩的裂纹」第1章提出，应于第10章前兑现，已逾期5章'},
                       {'type': 'promise_unaligned',
                        'severity': 'info',
                        'promise_id': 101,
                        'promise_title': '玉佩的裂纹',
                        'message': '承诺「玉佩的裂纹」无对齐记录，未确认文本中已体现'}]},
 'threads': {'code': 0,
             'message': 'success',
             'data': [{'type': 'thread_dormant',
                       'severity': 'warning',
                       'thread_id': 201,
                       'thread_title': '身世之谜',
                       'message': '线索「身世之谜」活跃但已14章无推进（最后:第1章）'}]},
 'items_minch': {'code': 0, 'message': 'success', 'data': []},
 'physical_other': {'code': 0,
                    'message': 'success',
                    'data': [{'type': 'physical_break',
                              'severity': 'warning',
                              'character': '丙',
                              'chapters': [1, 3],
                              'message': '第1章重伤 → 第3章健康，中间1章无过渡'}]},
 'review': {'code': 0,
            'message': 'success',
            'data': {'chapter': 7,
                     'mode': 'light',
                     'overall_score': 88,
                     'status': 'WARNING',
                     'agents': [{'agent': 'continuity',
                                 'chapter': 7,
                                 'score': 88,
                                 'status': 'WARNING',
                                 'findings': [{'level': 'warning',
                                               'message': '第 3 段转场过快',
                                               'evidence': '他推门而入',
                                               'suggestion': '补一句过渡',
                                               'source': 'continuity'}],
                                 'error': None},
                                {'agent': 'prose',
                                 'chapter': 7,
                                 'score': 88,
                                 'status': 'WARNING',
                                 'findings': [{'level': 'warning',
                                               'message': '第 3 段转场过快',
                                               'evidence': '他推门而入',
                                               'suggestion': '补一句过渡',
                                               'source': 'prose'}],
                                 'error': None},
                                {'agent': 'plot',
                                 'chapter': 7,
                                 'score': 88,
                                 'status': 'WARNING',
                                 'findings': [{'level': 'warning',
                                               'message': '第 3 段转场过快',
                                               'evidence': '他推门而入',
                                               'suggestion': '补一句过渡',
                                               'source': 'plot'}],
                                 'error': None}],
                     'chief_editor': {'agent': 'chief_editor',
                                      'chapter': 7,
                                      'score': 88,
                                      'status': 'WARNING',
                                      'must_fix': [{'agent': 'continuity',
                                                    'message': '转场过快',
                                                    'suggestion': '补过渡'}],
                                      'should_fix': [{'agent': 'prose',
                                                      'message': '句长偏匀',
                                                      'suggestion': '错落句长'}],
                                      'summary': '整体可用，需修一处转场。',
                                      'findings': [],
                                      'error': None},
                     'summary': {'total_agents': 3,
                                 'pass_count': 0,
                                 'warn_count': 3,
                                 'fail_count': 0,
                                 'must_fix_count': 1,
                                 'should_fix_count': 1}}},
 'unified': {'success': True,
             'data': {'mode': 'light',
                      'agents': {'chapter': 7,
                                 'mode': 'light',
                                 'overall_score': 88,
                                 'status': 'WARNING',
                                 'agents': [{'agent': 'continuity',
                                             'chapter': 7,
                                             'score': 88,
                                             'status': 'WARNING',
                                             'findings': [{'level': 'warning',
                                                           'message': '第 3 段转场过快',
                                                           'evidence': '他推门而入',
                                                           'suggestion': '补一句过渡',
                                                           'source': 'continuity'}],
                                             'error': None},
                                            {'agent': 'prose',
                                             'chapter': 7,
                                             'score': 88,
                                             'status': 'WARNING',
                                             'findings': [{'level': 'warning',
                                                           'message': '第 3 段转场过快',
                                                           'evidence': '他推门而入',
                                                           'suggestion': '补一句过渡',
                                                           'source': 'prose'}],
                                             'error': None},
                                            {'agent': 'plot',
                                             'chapter': 7,
                                             'score': 88,
                                             'status': 'WARNING',
                                             'findings': [{'level': 'warning',
                                                           'message': '第 3 段转场过快',
                                                           'evidence': '他推门而入',
                                                           'suggestion': '补一句过渡',
                                                           'source': 'plot'}],
                                             'error': None}],
                                 'chief_editor': {'agent': 'chief_editor',
                                                  'chapter': 7,
                                                  'score': 88,
                                                  'status': 'WARNING',
                                                  'must_fix': [{'agent': 'continuity',
                                                                'message': '转场过快',
                                                                'suggestion': '补过渡'}],
                                                  'should_fix': [{'agent': 'prose',
                                                                  'message': '句长偏匀',
                                                                  'suggestion': '错落句长'}],
                                                  'summary': '整体可用，需修一处转场。',
                                                  'findings': [],
                                                  'error': None},
                                 'summary': {'total_agents': 3,
                                             'pass_count': 0,
                                             'warn_count': 3,
                                             'fail_count': 0,
                                             'must_fix_count': 1,
                                             'should_fix_count': 1}},
                      'guards': {'findings': [{'category': 'meme_overuse',
                                     'level': 'info',
                                     'message': '梗密度正常: 0.0 个/千字，连续无梗章节: 0 章'}],
                       'findings_count': {'error': 0, 'info': 1, 'warning': 0},
                       'guards_run': 4,
                       'max_score': 100,
                       'mode': 'draft',
                       'results': [{'findings': [],
                                    'guard': 'anti_ai',
                                    'max_score': 100,
                                    'metrics': {},
                                    'score': 0,
                                    'status': 'pass',
                                    'summary': '反AI腔检测: PASS (得分: 0/100)'},
                                   {'findings': [],
                                    'guard': 'hallucination',
                                    'max_score': 100,
                                    'metrics': {'allowed_new_canon_count': 0,
                                                'blocked_items': [],
                                                'canon_confirmed_count': 0,
                                                'canon_evidence_map_path': '',
                                                'chapter_no': 7,
                                                'claims_checked': 0,
                                                'contradictions': [],
                                                'evidence_coverage': 1.0,
                                                'final_decision': 'PASS',
                                                'forgotten_state_items': [],
                                                'hard_claims_without_source': 0,
                                                'inferred_claims_count': 0,
                                                'new_canon_items': [],
                                                'soft_detail_count': 0,
                                                'status': 'PASS',
                                                'total_checks': 0,
                                                'unsupported_claims': []},
                                    'score': 100,
                                    'status': 'pass',
                                    'summary': '幻觉检测覆盖: 100.00%'},
                                   {'findings': [],
                                    'guard': 'padding',
                                    'max_score': 100,
                                    'metrics': {},
                                    'score': 0,
                                    'status': 'pass',
                                    'summary': '水文检测: PASS (得分: 0/100)'},
                                   {'findings': [{'category': 'meme_overuse',
                                                  'level': 'info',
                                                  'message': '梗密度正常: 0.0 个/千字，连续无梗章节: 0 章'}],
                                    'guard': 'meme_overuse',
                                    'max_score': 100,
                                    'metrics': {'density': 0.0,
                                                'flat_chapters': 0,
                                                'threshold_density': 3.0,
                                                'threshold_flat': 5},
                                    'score': 100,
                                    'status': 'pass',
                                    'summary': '梗过度检测: PASS (密度 0.0/千字, 连续无梗 0 章)'}],
                       'score': 50.0,
                       'status': 'pass',
                       'summary': 'Guard检查: PASS (4个Guard, 平均分50.0/100)',
                       'total_score': 200},
                      'revision_plan': None,
                      'overall_score': 88}},
 'unified_minimal': {'success': True,
                     'data': {'mode': 'light',
                              'agents': {'chapter': 1,
                                         'mode': 'light',
                                         'overall_score': 88,
                                         'status': 'WARNING',
                                         'agents': [{'agent': 'continuity',
                                                     'chapter': 1,
                                                     'score': 88,
                                                     'status': 'WARNING',
                                                     'findings': [{'level': 'warning',
                                                                   'message': '第 3 段转场过快',
                                                                   'evidence': '他推门而入',
                                                                   'suggestion': '补一句过渡',
                                                                   'source': 'continuity'}],
                                                     'error': None},
                                                    {'agent': 'prose',
                                                     'chapter': 1,
                                                     'score': 88,
                                                     'status': 'WARNING',
                                                     'findings': [{'level': 'warning',
                                                                   'message': '第 3 段转场过快',
                                                                   'evidence': '他推门而入',
                                                                   'suggestion': '补一句过渡',
                                                                   'source': 'prose'}],
                                                     'error': None},
                                                    {'agent': 'plot',
                                                     'chapter': 1,
                                                     'score': 88,
                                                     'status': 'WARNING',
                                                     'findings': [{'level': 'warning',
                                                                   'message': '第 3 段转场过快',
                                                                   'evidence': '他推门而入',
                                                                   'suggestion': '补一句过渡',
                                                                   'source': 'plot'}],
                                                     'error': None}],
                                         'chief_editor': {'agent': 'chief_editor',
                                                          'chapter': 1,
                                                          'score': 88,
                                                          'status': 'WARNING',
                                                          'must_fix': [{'agent': 'continuity',
                                                                        'message': '转场过快',
                                                                        'suggestion': '补过渡'}],
                                                          'should_fix': [{'agent': 'prose',
                                                                          'message': '句长偏匀',
                                                                          'suggestion': '错落句长'}],
                                                          'summary': '整体可用，需修一处转场。',
                                                          'findings': [],
                                                          'error': None},
                                         'summary': {'total_agents': 3,
                                                     'pass_count': 0,
                                                     'warn_count': 3,
                                                     'fail_count': 0,
                                                     'must_fix_count': 1,
                                                     'should_fix_count': 1}},
                              'guards': {'findings': [{'category': 'meme_overuse',
                                             'level': 'info',
                                             'message': '梗密度正常: 0.0 个/千字，连续无梗章节: 0 章'}],
                               'findings_count': {'error': 0, 'info': 1, 'warning': 0},
                               'guards_run': 4,
                               'max_score': 100,
                               'mode': 'draft',
                               'results': [{'findings': [],
                                            'guard': 'anti_ai',
                                            'max_score': 100,
                                            'metrics': {},
                                            'score': 0,
                                            'status': 'pass',
                                            'summary': '反AI腔检测: PASS (得分: 0/100)'},
                                           {'findings': [],
                                            'guard': 'hallucination',
                                            'max_score': 100,
                                            'metrics': {'allowed_new_canon_count': 0,
                                                        'blocked_items': [],
                                                        'canon_confirmed_count': 0,
                                                        'canon_evidence_map_path': '',
                                                        'chapter_no': 1,
                                                        'claims_checked': 0,
                                                        'contradictions': [],
                                                        'evidence_coverage': 1.0,
                                                        'final_decision': 'PASS',
                                                        'forgotten_state_items': [],
                                                        'hard_claims_without_source': 0,
                                                        'inferred_claims_count': 0,
                                                        'new_canon_items': [],
                                                        'soft_detail_count': 0,
                                                        'status': 'PASS',
                                                        'total_checks': 0,
                                                        'unsupported_claims': []},
                                            'score': 100,
                                            'status': 'pass',
                                            'summary': '幻觉检测覆盖: 100.00%'},
                                           {'findings': [],
                                            'guard': 'padding',
                                            'max_score': 100,
                                            'metrics': {},
                                            'score': 0,
                                            'status': 'pass',
                                            'summary': '水文检测: PASS (得分: 0/100)'},
                                           {'findings': [{'category': 'meme_overuse',
                                                          'level': 'info',
                                                          'message': '梗密度正常: 0.0 个/千字，连续无梗章节: 0 章'}],
                                            'guard': 'meme_overuse',
                                            'max_score': 100,
                                            'metrics': {'density': 0.0,
                                                        'flat_chapters': 0,
                                                        'threshold_density': 3.0,
                                                        'threshold_flat': 5},
                                            'score': 100,
                                            'status': 'pass',
                                            'summary': '梗过度检测: PASS (密度 0.0/千字, 连续无梗 0 章)'}],
                               'score': 50.0,
                               'status': 'pass',
                               'summary': 'Guard检查: PASS (4个Guard, 平均分50.0/100)',
                               'total_score': 200},
                              'revision_plan': None,
                              'overall_score': 88}},
 'arc_check_empty': {'code': 0,
                     'message': 'success',
                     'data': {'status': 'OK',
                              'total_findings': 0,
                              'critical': 0,
                              'warnings': 0,
                              'infos': 0,
                              'findings': []}}}


# ---------------------------------------------------------------
# a：8 处删净 + 孤儿函数必须不存在 + 未改族仍在
# ---------------------------------------------------------------
def _direction_violations(src: str) -> List[str]:
    """方向性谓词（S6 版）：8 处必须直连 CREATIVE，且不许再有 B 臂开关或 _svc 残留。

    反向验证拿它当标尺：把任一处串改回 pre-S6 形态（if not _CREATIVE_LEGACY_SQL_AB: …），
    这里必报名字。
    """
    tree = ast.parse(src)
    bad: List[str] = []
    seen = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef) and node.name in SLICE_FUNCS:
            seen.add(node.name)
            body = ast.get_source_segment(src, node) or ""
            if "_svc" in body or "CREATIVE." not in body or "_CREATIVE_LEGACY_SQL_AB" in body:
                bad.append(node.name)
    missing = sorted(SLICE_FUNCS - seen)
    if missing:
        bad.append("missing:" + ",".join(missing))
    return bad


def test_a_slice_b_arms_are_gone() -> None:
    """8 处 B 臂删净：开关 15 → 7，8 个函数体里再无内联实现。"""
    src = Path(creative_api.__file__).read_text(encoding="utf-8")

    assert src.count("if not _CREATIVE_LEGACY_SQL_AB:") == 0, (
        "B 臂开关只许降不许升（T-309 S7 开关归零后是 0，实为 "
        + str(src.count("if not _CREATIVE_LEGACY_SQL_AB:")) + "）")
    assert src.count("CREATIVE.") >= 66, (
        "直连点只许增不许减（S6 前是 66，实为 " + str(src.count("CREATIVE.")) + "）")
    assert src.count("_creative_svc") == 0, (
        "S8 之后连 getter 的 def 都不许留（实为 " + str(src.count("_creative_svc")) + "）")
    assert src.count("if _svc is not None") == 0, "getter 分支必须归零"
    assert not hasattr(creative_api, "_creative_svc"), "S8 已删的本地解析点又回来了"
    assert "B5 A/B 对照臂" not in src, "A/B 开关的说明注释已随 S8 删除"

    assert _direction_violations(src) == [], "本切片还有调用点没直连: " + repr(_direction_violations(src))


def test_a_slice_bodies_have_no_inline_impl() -> None:
    """逐处 AST：8 个函数体里不许再出现 B 臂的四种实现痕迹。"""
    src = Path(creative_api.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    #: B 臂的四种实现痕迹（用模块名 pipeline_router 而不是 run_pipeline，
    #: 否则 run_pipeline_review 会命中自己的函数名）
    banned = ("ArcChecker(", "DATA_DIR", "run_agent_review", "pipeline_router",
              "app.services.proseforge", "_CREATIVE_LEGACY_SQL_AB")
    hit = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef) and node.name in SLICE_FUNCS:
            hit += 1
            body = ast.get_source_segment(src, node) or ""
            for marker in banned:
                assert marker not in body, node.name + " 里还有 B 臂残留: " + marker
    assert hit == len(SLICE_FUNCS), "未找到预期的 8 个函数（命中 " + str(hit) + "）"


def test_a_orphan_safe_row_to_dict_is_gone() -> None:
    """S5 实测零引用的孤儿：S6 裁决删掉，断言方向从「必须保留」翻成「必须不存在」。"""
    src = Path(creative_api.__file__).read_text(encoding="utf-8")
    assert "_safe_row_to_dict" not in src, "_safe_row_to_dict 零引用，S6 已裁决删除"
    assert not hasattr(creative_api, "_safe_row_to_dict"), "模块上不该还挂得着这个孤儿"

    tree = ast.parse(src)
    defs = {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    assert "_safe_row_to_dict" not in defs
    loads = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    attrs = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    assert "_safe_row_to_dict" not in loads and "_safe_row_to_dict" not in attrs


def test_a_next_batch_s7_switch_is_gone() -> None:
    """S7 的 7 处（revision 4 + proseforge/anomalies 3）已由 T-309 删净 B 臂，开关归零。"""
    src = Path(creative_api.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    hit = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef) and node.name in NEXT_BATCH_FUNCS:
            hit += 1
            body = ast.get_source_segment(src, node) or ""
            assert "_CREATIVE_LEGACY_SQL_AB" not in body, node.name + " 的 B 臂开关没删净（T-309 S7）"
            assert "CREATIVE." in body, node.name + " 没有直连 CREATIVE"
            assert "_svc = _creative_svc()" not in body, node.name + " 不该再用 getter"
    assert hit == len(NEXT_BATCH_FUNCS), "未找到预期的 S7 函数（命中 " + str(hit) + "）"


# ---------------------------------------------------------------
# b：弧线 6 个端点 + 变体（递归冻结；含空 findings 与全 findings）
# ---------------------------------------------------------------
def test_b_arc_full_check_frozen(build_arm) -> None:
    """全 findings（6 条）+ 四层嵌套：整份响应体逐字段对冻结值。"""
    arm = build_arm()
    data = assert_frozen("arc-check", arm.request("POST", "/api/creative/story/arc-check",
                                                 {"novel_id": NOVEL_ID}), "arc_check",
                         expect_findings=6)["data"]
    assert data["status"] == "CRITICAL"
    assert (data["total_findings"], data["critical"], data["warnings"], data["infos"]) == (6, 1, 4, 1)
    kinds = sorted(f["type"] for f in data["findings"])
    assert kinds == ["emotional_swing", "item_void", "physical_break",
                     "promise_overdue", "promise_unaligned", "thread_dormant"], kinds
    assert all("severity" in f and "message" in f for f in data["findings"])


def test_b_arc_check_types_filter_frozen(build_arm) -> None:
    """check_types 是 run_arc_check 独有的入参：过滤后仍要逐字段对冻结值。"""
    arm = build_arm()
    data = assert_frozen("arc-check-filtered", arm.request(
        "POST", "/api/creative/story/arc-check",
        {"novel_id": NOVEL_ID, "check_types": ["physical", "item"]}),
        "arc_check_filtered", expect_findings=2)["data"]
    assert sorted(f["type"] for f in data["findings"]) == ["item_void", "physical_break"]


def test_b_arc_physical_frozen(build_arm) -> None:
    arm = build_arm()
    data = assert_frozen("arc-physical", arm.request(
        "POST", "/api/creative/story/arc-check/physical", {"novel_id": NOVEL_ID}),
        "physical", expect_findings=1)["data"]
    assert data[0]["severity"] == "critical"
    assert data[0]["character"] == "甲"
    assert list(data[0]["chapters"]) == [1, 2], "chapters 由 tuple 编码成数组"


def test_b_arc_emotional_frozen(build_arm) -> None:
    arm = build_arm()
    data = assert_frozen("arc-emotional", arm.request(
        "POST", "/api/creative/story/arc-check/emotional", {"novel_id": NOVEL_ID}),
        "emotional", expect_findings=1)["data"]
    assert data[0]["character"] == "乙"
    assert data[0]["type"] == "emotional_swing"


def test_b_arc_items_frozen(build_arm) -> None:
    arm = build_arm()
    data = assert_frozen("arc-items", arm.request(
        "POST", "/api/creative/story/arc-check/items", {"novel_id": NOVEL_ID}),
        "items", expect_findings=1)["data"]
    assert data[0]["item"] == "玉佩"
    assert list(data[0]["chapters"]) == [1, 15]


def test_b_arc_promises_frozen(build_arm) -> None:
    arm = build_arm()
    data = assert_frozen("arc-promises", arm.request(
        "POST", "/api/creative/story/arc-check/promises", {"novel_id": NOVEL_ID}),
        "promises", expect_findings=2)["data"]
    assert sorted(f["type"] for f in data) == ["promise_overdue", "promise_unaligned"]
    assert {f["promise_id"] for f in data} == {101}, "非 open 的承诺不许进报告"


def test_b_arc_threads_frozen(build_arm) -> None:
    arm = build_arm()
    data = assert_frozen("arc-threads", arm.request(
        "POST", "/api/creative/story/arc-check/threads", {"novel_id": NOVEL_ID}),
        "threads", expect_findings=1)["data"]
    assert data[0]["thread_id"] == 201


def test_b_arc_min_max_chapter_frozen_empty(build_arm) -> None:
    """min_chapter 把 item 检查的第 1 章切掉 ⇒ 空 findings 的形态也要冻结（[] 而不是 {}）。"""
    arm = build_arm()
    data = assert_frozen("arc-items-min-ch", arm.request(
        "POST", "/api/creative/story/arc-check/items",
        {"novel_id": NOVEL_ID, "min_chapter": 5}), "items_minch", expect_findings=0)["data"]
    assert data == []


def test_b_arc_other_novel_is_isolated_frozen(build_arm) -> None:
    """另一本小说的 fixture 行不许漏进来。"""
    arm = build_arm()
    data = assert_frozen("arc-physical-other", arm.request(
        "POST", "/api/creative/story/arc-check/physical", {"novel_id": OTHER_NOVEL_ID}),
        "physical_other", expect_findings=1)["data"]
    assert data[0]["character"] == "丙"


def test_b_arc_empty_db_frozen_empty(build_arm) -> None:
    """空库：DATA_DIR 探针仍在（引擎直连 paths.DATA_DIR/novel.db），整份响应体冻结。"""
    arm = build_arm(seeded=False)
    data = assert_frozen("arc-check-empty", arm.request(
        "POST", "/api/creative/story/arc-check", {"novel_id": NOVEL_ID}),
        "arc_check_empty", expect_findings=0)["data"]
    assert data["status"] == "OK"
    assert data["total_findings"] == 0


# ---------------------------------------------------------------
# c：pipeline review / run-unified 递归冻结（LLM 已桩住）
# ---------------------------------------------------------------
REVIEW_BODY = {
    "content": "他推门而入，雨声骤停。长老没有回头。",
    "chapter_no": 7,
    "mode": "light",
    "context": {"previous_chapter_summary": {"content_preview": "巷口", "ending_hook": "敲门"}},
}


def test_c_pipeline_review_frozen(build_arm, llm_stub) -> None:
    arm = build_arm()
    data = assert_frozen("pipeline-review", arm.request(
        "POST", "/api/creative/pipeline/review", REVIEW_BODY), "review")["data"]
    assert data["mode"] == "light"
    assert data["overall_score"] == 88, "LLM 桩返回的分数必须落到 overall_score"
    assert [x["agent"] for x in data["agents"]] == ["continuity", "prose", "plot"]
    assert data["chief_editor"]["summary"] == "整体可用，需修一处转场。"
    assert set(data["summary"]) == {"total_agents", "pass_count", "warn_count",
                                    "fail_count", "must_fix_count", "should_fix_count"}
    assert len(llm_stub.calls) == 4, "单臂 review 应调 4 次桩（3 agent + 总编），实际 " + str(len(llm_stub.calls))


UNIFIED_BODY = {"text": "他推门而入，雨声骤停。", "chapter_no": 7, "mode": "light", "novel_id": ""}


def test_c_unified_pipeline_frozen(build_arm, llm_stub) -> None:
    arm = build_arm()
    data = assert_frozen("pipeline-unified", arm.request(
        "POST", "/api/creative/pipeline/run-unified", UNIFIED_BODY), "unified")["data"]
    assert set(data) == {"mode", "agents", "guards", "revision_plan", "overall_score"}, sorted(data)
    assert data["mode"] == "light"
    # T-315 修掉的两处存量缺口（原冻结值 overall_score=0 / guards={'error': ...} 已随修复更新）：
    # ① run_pipeline 改取 overall_score（兼容旧键 score），顶层不再是 0；
    # ② run_guards 是同步函数，去掉多余的 await，guards 分支真的跑出了守卫结果。
    assert data["overall_score"] == 88
    assert data["agents"]["overall_score"] == 88
    assert "error" not in data["guards"], "guards 分支不该再有 error 字段"
    assert data["guards"]["guards_run"] >= 1
    assert data["guards"]["status"] in {"pass", "warning", "fail"}
    assert data["revision_plan"] is None, "light 模式不该跑 revision planner"
    assert len(llm_stub.calls) == 4, "单臂 run-unified 应调 4 次桩，实际 " + str(len(llm_stub.calls))


def test_c_unified_pipeline_takes_bare_dict(build_arm) -> None:
    """run_unified_pipeline 收裸 dict：缺字段必须走 .get 默认值（S6 删 B 臂不许改默认值）。"""
    arm = build_arm()
    assert_frozen("pipeline-unified-minimal", arm.request(
        "POST", "/api/creative/pipeline/run-unified", {"text": "只有正文"}), "unified_minimal")
    src = Path(creative_api.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    node = next(n for n in ast.walk(tree)
                if isinstance(n, ast.AsyncFunctionDef) and n.name == "run_unified_pipeline")
    body = ast.get_source_segment(src, node) or ""
    for default in ('request.get("text", "")', 'request.get("chapter_no", 1)',
                    'request.get("mode", "light")', 'request.get("novel_id", "")'):
        assert default in body, "裸 dict 的 .get 默认值被改了: " + default


# ---------------------------------------------------------------
# d：方向性断言（记账代理；get_db() 命中 0）
# ---------------------------------------------------------------
def test_d_direction_arc_via_accounting_proxy(build_arm) -> None:
    """A 臂 6 个弧线方法全被摸到，且一次都不走 creative_api.get_db()。"""
    arm = build_arm()
    for path, _ in ARC_ENDPOINTS:
        assert arm.request("POST", path, {"novel_id": NOVEL_ID}).status_code == 200, path

    missing = ARC_SERVICE_METHODS - set(arm.spy.calls)
    assert not missing, "A 臂没有直连这些 CREATIVE 方法（调用点被改回内联写了？）: " + str(sorted(missing))
    assert set(arm.spy.calls) <= ARC_SERVICE_METHODS, "弧线端点打到了别的服务方法: " + str(arm.spy.calls)
    assert arm.db_bomb.hits == 0, "弧线端点走了 creative_api.get_db() 内联连接: " + str(arm.db_bomb.hits)


def test_d_direction_pipeline_via_accounting_proxy(build_arm) -> None:
    arm = build_arm()
    assert arm.request("POST", "/api/creative/pipeline/review", REVIEW_BODY).status_code == 200
    assert arm.request("POST", "/api/creative/pipeline/run-unified", UNIFIED_BODY).status_code == 200
    assert set(arm.spy.calls) == PIPELINE_SERVICE_METHODS, "pipeline 端点没直连: " + str(arm.spy.calls)
    assert arm.db_bomb.hits == 0, "pipeline 端点走了 creative_api.get_db(): " + str(arm.db_bomb.hits)


PRE_S6_PHYSICAL = (
    "    if not _CREATIVE_LEGACY_SQL_AB:\n"
    '        return {"code": 0, "message": "success", "data": await CREATIVE.arc_physical(\n'
    "            req.novel_id, req.min_chapter, req.max_chapter\n"
    "        )}\n"
    "    return {}\n"
)

POST_S6_PHYSICAL = (
    '    return {"code": 0, "message": "success", "data": await CREATIVE.arc_physical(\n'
    "        req.novel_id, req.min_chapter, req.max_chapter\n"
    "    )}\n"
)


def test_d_reverse_check_reverting_one_call_site_turns_direction_red() -> None:
    """反向验证的自动化形态：把一处串改回 pre-S6 形态，方向性谓词必须点名它。"""
    src = Path(creative_api.__file__).read_text(encoding="utf-8")
    assert _direction_violations(src) == []

    reverted = src.replace(POST_S6_PHYSICAL, PRE_S6_PHYSICAL)
    assert reverted != src, "串改没落地（源文本变了？）"
    assert _direction_violations(reverted) == ["check_physical_continuity"], _direction_violations(reverted)


# ---------------------------------------------------------------
# e：本批 8 处全是读族（无落库）
# ---------------------------------------------------------------
WRITE_MARKERS = ("INSERT ", "UPDATE ", "DELETE ", "commit(", "executescript(")


def test_e_slice_has_no_inline_writes() -> None:
    src = Path(creative_api.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef) and node.name in SLICE_FUNCS:
            body = ast.get_source_segment(src, node) or ""
            for marker in WRITE_MARKERS:
                assert marker not in body, node.name + " 里出现了写库动作: " + marker


def test_e_arc_checks_leave_business_tables_untouched(build_arm) -> None:
    """落库校验 + 清理证据：跑完 8 个端点后业务表行数与表集合都不变。"""
    arm = build_arm()
    before = {t: _table_rows(arm.db_path, t) for t in BUSINESS_TABLES}
    before_tables = _table_names(arm.db_path)
    before_align = _table_rows(arm.db_path, "arc_alignments")

    for path, _ in ARC_ENDPOINTS:
        assert arm.request("POST", path, {"novel_id": NOVEL_ID}).status_code == 200, path
    assert arm.request("POST", "/api/creative/pipeline/review", REVIEW_BODY).status_code == 200
    assert arm.request("POST", "/api/creative/pipeline/run-unified", UNIFIED_BODY).status_code == 200

    after = {t: _table_rows(arm.db_path, t) for t in BUSINESS_TABLES}
    assert after == before, "弧线/pipeline 两族写库了（本批应当全是读族）"
    assert _table_names(arm.db_path) == before_tables, "_ensure_tables 之外的建表动作不该发生"

    def _rows_wo_created_at(rows: List[dict]) -> List[dict]:
        return [{k: v for k, v in row.items() if k != "created_at"} for row in rows]

    assert _rows_wo_created_at(_table_rows(arm.db_path, "arc_alignments")) == _rows_wo_created_at(before_align), (
        "弧线检查往 arc_alignments 写了行")


# ---------------------------------------------------------------
# f：冻结灵敏度（证明比对的不是「一个空」）
# ---------------------------------------------------------------
def test_f_freeze_catches_dropped_finding(build_arm) -> None:
    """删掉一条 finding ⇒ 冻结必须红。"""
    arm = build_arm()
    good = arm.request("POST", "/api/creative/story/arc-check", {"novel_id": NOVEL_ID})
    stripped = json.loads(json.dumps(good.json()))
    stripped["data"]["findings"] = stripped["data"]["findings"][:-1]
    with pytest.raises(AssertionError):
        assert_frozen("drop-finding", _StubResponse(stripped), "arc_check")


def test_f_freeze_catches_nested_value_drift(build_arm) -> None:
    """只改嵌套一层里的字段值（findings[0].message）⇒ 必须红，钉住「递归比值」。"""
    arm = build_arm()
    good = arm.request("POST", "/api/creative/story/arc-check", {"novel_id": NOVEL_ID})
    drifted = json.loads(json.dumps(good.json()))
    drifted["data"]["findings"][0]["message"] = drifted["data"]["findings"][0]["message"] + "（改）"
    with pytest.raises(AssertionError):
        assert_frozen("drift-nested", _StubResponse(drifted), "arc_check")


def test_f_freeze_catches_nested_key_drift(build_arm) -> None:
    """只删嵌套里一个键（findings[1].severity）⇒ 递归形状检查必须红。"""
    arm = build_arm()
    good = arm.request("POST", "/api/creative/story/arc-check", {"novel_id": NOVEL_ID})
    drifted = json.loads(json.dumps(good.json()))
    drifted["data"]["findings"][1].pop("severity", None)
    with pytest.raises(AssertionError):
        assert_frozen("drift-key", _StubResponse(drifted), "arc_check")


# ---------------------------------------------------------------
# g：LLM 最小桩（A 臂必须真调模型；网关炸弹 0 次触发）
# ---------------------------------------------------------------
def test_g_llm_minimal_stub_is_really_called(build_arm, llm_stub) -> None:
    """桩留在 7 个 agent 模块上、网关函数被换成炸弹：A 臂必须走桩，炸弹一次都不许炸。"""
    arm = build_arm()
    assert arm.request("POST", "/api/creative/pipeline/review", REVIEW_BODY).status_code == 200
    after_review = len(llm_stub.calls)
    assert after_review > 0, "A 臂没走 LLM 桩：pipeline review 应当真调模型"

    assert arm.request("POST", "/api/creative/pipeline/run-unified", UNIFIED_BODY).status_code == 200
    assert len(llm_stub.calls) > after_review, "run-unified 没有再调桩"

    assert llm_stub.boom_hits == 0, "网关炸弹被触发：有调用绕开了桩"
    assert creative_local.CREATIVE.__class__.__name__ == "CreativeService"

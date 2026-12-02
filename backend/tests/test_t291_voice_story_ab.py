"""T-305（B5 收尾 S5）：creative 域 voice / story 两族 7 处的 **A-only 收口**。

T-291 原本是这两族的 A/B 对冲（A 臂 CREATIVE / B 臂 `if not _CREATIVE_LEGACY_SQL_AB:`
后面的内联回退）。T-305 S5 把这 7 处 B 臂**整段删净**，于是本文件从"对冲"改成
"收口验证"——对冲的强度不能降，只换抓手：

| 原抓手 | S5 后的抓手 |
|---|---|
| A 臂 / B 臂各打一次，逐字段相等 | 同一端点按 `_CREATIVE_LEGACY_SQL_AB` **两种取值**各打一次 ⇒ 输出必须逐字节相同（开关对这 7 处已完全失活） |
| B 臂走内联 `get_standalone_db()` 当方向证据 | `_SpyCreative` 记账：即使把开关置 True（legacy 模式），7 个 CREATIVE 方法仍必须被调到；内联无参开库次数必须为 0 |
| 源码断言"函数体内必须有开关" | 源码断言"函数体内**不得**有开关"（`_assert_a_only_body`），并用一段假 B 臂源码反向验证这条断言真的会红 |

本切片独有的三件事
------------------
1. **voice 是同步族**：CreativeService.list_voice_packs 是同步 `@staticmethod`、返回 dict，
   await 一下就变成 coroutine 而不是 dict（端点直接 500）。源码级 + 运行期两条断言钉死"没有 await"。
2. **voice/list 的 count 字段是服务侧没有的**：服务侧只返回 `{"pack_ids", "packs"}`，
   端点契约里还有 count，由 `_voice_list_payload` 一处补齐。删 B 臂时该助手必须仍在、
   且 A 臂仍调它——`count` 值必须等于 packs 长度（源码级 + 运行期双钉）。
3. **story 三处都开库**：A 臂经 domain_services 走 `get_standalone_db("app")`。
   S5 前"开库形态"（`"app"` vs 无参）本来就是两臂的方向证据；S5 后 B 臂没了，
   形态抓手换成"**记账代理 + 显式期望**"：`("app",)` 必须出现、`()` 必须为 0。
   contract / commit 还**真的落库**，落库行与响应逐字段相等。

门（与任务书对齐）
------------------
a 7 处删净（开关 22→15，函数体内再无开关）；b voice 读；c voice 写；d story 三处 + 落库；
e 方向性（记账 + 开库形态）；f 灵敏度（删 count / 改值 / 改键 / 假 B 臂源码必红）；
g 同步方法未被 await；h 端点边界矩阵（≥12 例，含 404 / 422 / 空体）。
"""
from __future__ import annotations

import ast
import inspect
import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.api.creative as creative_api
import app.core.database as db_core
from app.core import paths
from app.services import creative_local

NOVEL_ID = 990291
OTHER_NOVEL_ID = 770291
CHAPTER_NO = 7

#: 易变字段：自增 id / 时间戳
VOLATILE_KEYS = frozenset({"id", "created_at", "updated_at"})

#: 契约：A 臂 CREATIVE.story_contract 走的 LLM 返回（patch 掉 call_llm，两臂同一份）
CONTRACT_LLM_JSON = json.dumps(
    {
        "chapter_no": CHAPTER_NO,
        "chapter_title": "第七章 门口的雨",
        "chapter_type": "normal",
        "required_scene_goal": "让主角在雨里认出长老",
        "active_characters": ["主角", "长老"],
        "open_promises_to_keep": ["玉佩的裂纹"],
        "forbidden_changes": ["长老不会武功"],
        "target_scenes": ["巷口", "屋檐下"],
        "emotional_arc": "警觉 → 释然",
        "tension_target": 62,
    },
    ensure_ascii=False,
)

# ---------------------------------------------------------------
# fixture：app 库（story 三处都读写 pf_story_*）
# ---------------------------------------------------------------
STORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS novels (id INTEGER PRIMARY KEY, title TEXT);
CREATE TABLE IF NOT EXISTS pf_story_contracts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT,
    chapter_no INTEGER,
    contract_type TEXT DEFAULT 'chapter',
    contract_json TEXT,
    created_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS pf_story_commits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT,
    chapter_no INTEGER,
    commit_json TEXT,
    event_ledger TEXT,
    created_at TEXT DEFAULT (datetime('now'))
);
"""

#: 3 个 chapter 合同（ch1/2/3）+ 1 个非 chapter 合同（ch4，必须被 contract_type 过滤掉）
CONTRACT_ROWS = [
    (NOVEL_ID, 1, "chapter", json.dumps({"chapter_no": 1, "word_budget": 3000}, ensure_ascii=False)),
    (NOVEL_ID, 2, "chapter", json.dumps({"chapter_no": 2, "word_budget": 3200}, ensure_ascii=False)),
    (NOVEL_ID, 3, "chapter", json.dumps({"chapter_no": 3, "word_budget": 3400}, ensure_ascii=False)),
    (NOVEL_ID, 4, "scene", json.dumps({"chapter_no": 4, "word_budget": 900}, ensure_ascii=False)),
]

#: ch1 有字数（正常）、ch2 是空提交（word_count<=0 ⇒ failures）、ch3 无提交（⇒ warnings）
COMMIT_ROWS = [
    (NOVEL_ID, 1, json.dumps({"chapter_no": 1, "word_count": 2814}, ensure_ascii=False)),
    (NOVEL_ID, 2, json.dumps({"chapter_no": 2, "word_count": 0}, ensure_ascii=False)),
]


def _build_app_db(db_path: Path) -> None:
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(STORY_SCHEMA)
        conn.execute("INSERT INTO novels (id, title) VALUES (?, ?)", (NOVEL_ID, "雨夜"))
        conn.execute("INSERT INTO novels (id, title) VALUES (?, ?)", (OTHER_NOVEL_ID, "无关小说"))
        conn.executemany(
            "INSERT INTO pf_story_contracts (novel_id, chapter_no, contract_type, contract_json) VALUES (?,?,?,?)",
            CONTRACT_ROWS,
        )
        conn.executemany(
            "INSERT INTO pf_story_commits (novel_id, chapter_no, commit_json) VALUES (?,?,?)",
            COMMIT_ROWS,
        )
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------
# fixture：voice pack 目录（flag 两种取值共用同一份 ⇒ _source_file 绝对路径逐字节相同）
# ---------------------------------------------------------------
VOICE_PACK_FILES: Dict[str, str] = {
    # 合法包：只有它 is_valid
    "narrator.yaml": (
        "pack_id: vp-narrator\n"
        "name: 旁白\n"
        "role_type: narrator\n"
        "tone:\n"
        "  emotion_range:\n"
        "    calm: 0.4\n"
        "narration_levels:\n"
        "  dialect_level: 1\n"
        "usage_policy:\n"
        "  max_signature_lines_per_chapter: 2\n"
    ),
    # 越界数值（error）+ 未知情绪键（warning）
    "hero.yaml": (
        "pack_id: vp-hero\n"
        "name: 主角\n"
        "role_type: protagonist\n"
        "tone:\n"
        "  emotion_range:\n"
        "    calm: 1.6\n"
        "    unknown_mood: 0.5\n"
        "narration_levels:\n"
        "  dialect_level: 5\n"
    ),
    # bundle：两个子包都缺 role_type ⇒ validate 报 required field
    "bundle.yaml": (
        "pack_id: vp-bundle\n"
        "name: 群像\n"
        "type: character_voice_bundle\n"
        "protagonist:\n"
        "  pack_id: vp-bundle-protagonist\n"
        "  name: 主角（群像）\n"
        "elder:\n"
        "  pack_id: vp-bundle-elder\n"
        "  name: 长老\n"
    ),
}

EXPECTED_PACK_IDS = ["vp-bundle-elder", "vp-bundle-protagonist", "vp-hero", "vp-narrator"]


@pytest.fixture
def voice_dir(tmp_path, monkeypatch):
    """把 voice pack 搜索根指到 fixture 目录（loader 在 import 期就绑定了 DATA_DIR）。"""
    root = tmp_path / "proseforge_data"
    packs = root / "proseforge" / "packs" / "templates" / "voice_pack"
    packs.mkdir(parents=True)
    for name, text in VOICE_PACK_FILES.items():
        (packs / name).write_text(text, encoding="utf-8")

    import app.services.proseforge.voice.voice_pack_loader as loader

    monkeypatch.setattr(loader, "DATA_DIR", root)
    return root


@pytest.fixture
def contract_llm(monkeypatch):
    """flag 两种取值共用同一个确定性 LLM 返回（contract 会真的落库）。"""
    import app.services.proseforge.story.contract_builder as builder

    calls: List[dict] = []

    async def _fake_call_llm(*, messages, **_kwargs):
        calls.append({"messages": messages})
        return CONTRACT_LLM_JSON

    monkeypatch.setattr(builder, "call_llm", _fake_call_llm)
    return calls


# ---------------------------------------------------------------
# 记账代理 + 臂（S5 后只剩 A 臂，开关只作"失活"验证用）
# ---------------------------------------------------------------
class _SpyCreative:
    """CREATIVE 的记账代理：转发真身，同时记下被调到的服务方法名。

    「方向性」的抓手——只做字段比对是看不出调用点被改回内联写的。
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


class _Arm:
    """一臂：独立 fixture 库 + 独立 TestClient + 自己的一整套 patch。"""

    def __init__(self, name, client, db_path, patches, mp) -> None:
        self.name = name
        self.client = client
        self.db_path = db_path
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


@pytest.fixture
def build_arm(tmp_path, voice_dir, contract_llm, monkeypatch):
    counters: Dict[str, int] = {}

    def _build(
        arm: str,
        *,
        legacy_flag: bool = False,
        spy: Optional[_SpyCreative] = None,
        db_calls: Optional[List[tuple]] = None,
    ) -> _Arm:
        counters[arm] = counters.get(arm, 0) + 1
        suffix = arm + str(counters[arm])
        db_path = tmp_path / ("app_" + suffix + ".db")
        _build_app_db(db_path)
        vaults_dir = tmp_path / ("vaults_" + suffix)
        vaults_dir.mkdir()

        # S8（T-311）：A/B 开关对象本身已删除 ⇒ 连「置 True」这个动作都不存在了。
        assert not hasattr(creative_api, "_CREATIVE_LEGACY_SQL_AB"), "S8 已删的 A/B 开关又回来了"
        assert not hasattr(creative_api, "_creative_svc"), "S8 已删的本地解析点又回来了"
        _ = legacy_flag  # 历史参数：调用点保留，开关已失活到「对象不存在」
        patches: List[tuple] = [
            (paths, "DATABASE_PATH", db_path),
            (paths, "VAULTS_DIR", vaults_dir),
        ]
        if spy is not None:
            patches.append((creative_api, "CREATIVE", spy))
        if db_calls is not None:
            real = db_core.get_standalone_db

            async def _recording(*args, _real=real, **_kwargs):
                # 形态即方向：服务侧调 get_standalone_db("app")；
                # 内联回退才会调 get_standalone_db()（无参）——S5 后必须为 0。
                db_calls.append(tuple(args))
                return await _real(*args)

            patches.append((db_core, "get_standalone_db", _recording))

        app = FastAPI()
        app.include_router(creative_api.router, prefix="/api")
        return _Arm(arm, TestClient(app), db_path, patches, monkeypatch)

    return _build


# ---------------------------------------------------------------
# 比对核心：逐字段 + 键集合相等，只规范化 id / created_at
# ---------------------------------------------------------------
def _canon(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: ("<volatile>" if k in VOLATILE_KEYS else _canon(v)) for k, v in sorted(obj.items())}
    if isinstance(obj, list):
        return [_canon(v) for v in obj]
    return obj


def _item_keys(data: Any) -> List[str]:
    if not isinstance(data, list):
        return []
    return sorted({k for item in data if isinstance(item, dict) for k in item})


def assert_flag_invariant(tag: str, a_resp, b_resp, *, expect_items: Optional[int] = None) -> dict:
    """开关两种取值下的输出断言：状态码、顶层键集合、data 项键集合、逐字段值全部相等。

    S5 之前这是"A 臂 vs B 臂"；现在是"同一个 A 臂在 legacy 开关 True/False 下"。
    """
    assert a_resp.status_code == b_resp.status_code, (
        tag + ": 状态码不一致 flag=False=" + str(a_resp.status_code) + " flag=True=" + str(b_resp.status_code)
    )
    assert a_resp.status_code == 200, tag + ": 期望 200，实际 " + str(a_resp.status_code) + " :: " + a_resp.text[:400]
    a_body, b_body = a_resp.json(), b_resp.json()

    assert set(a_body) == set(b_body), (
        tag + ": 顶层键集合不一致 flag=False=" + str(sorted(a_body)) + " flag=True=" + str(sorted(b_body))
    )
    a_keys, b_keys = _item_keys(a_body.get("data")), _item_keys(b_body.get("data"))
    assert a_keys == b_keys, tag + ": data 项键集合不一致 " + str(a_keys) + " vs " + str(b_keys)

    a_canon, b_canon = _canon(a_body), _canon(b_body)
    assert a_canon == b_canon, (
        tag + ": 逐字段不相等 || flag=False=" + json.dumps(a_canon, ensure_ascii=False, sort_keys=True)
        + " || flag=True=" + json.dumps(b_canon, ensure_ascii=False, sort_keys=True)
    )

    if expect_items is not None:
        a_data, b_data = a_body.get("data"), b_body.get("data")
        if isinstance(a_data, list):
            assert len(a_data) == len(b_data) == expect_items, (
                tag + ": 条数 " + str(len(a_data)) + "/" + str(len(b_data)) + " 期望 " + str(expect_items)
            )
    return a_body


class _StubResponse:
    """把 dict 包成"像 resp"的东西，供灵敏度用例比较。"""

    def __init__(self, body: dict) -> None:
        self._body = dict(body)
        self.status_code = self._body.pop("__status__", 200)
        self.text = json.dumps(self._body, ensure_ascii=False)

    def json(self) -> dict:
        return self._body


def _one(build_arm, tag: str, **kwargs):
    """S8（T-311）：开关对象已删除 ⇒ 只剩一个活体，不再造「第二条路」。"""
    return build_arm(tag, **kwargs)


def assert_contract(tag: str, resp, *, expect_items: Optional[int] = None) -> dict:
    """单一活体的契约断言（S8 版）：状态码 + 信封 + 条数。

    旧版比的是「同一端点在开关两种取值下逐字段相等」；开关对象被删掉以后那个对照
    不再存在（两臂跑的是同一份代码，比的是恒等）。判据因此换成**绝对**形态：这里钉形状
    与条数，紧随其后的逐字段字面量断言钉值。f 段灵敏度用例继续用 assert_flag_invariant
    比「真响应 vs 篡改副本」—— 那个对照是真的，不在这里替换。
    """
    assert resp.status_code == 200, (
        tag + ": 期望 200，实际 " + str(resp.status_code) + " :: " + resp.text[:400]
    )
    body = resp.json()
    assert isinstance(body, dict), tag + ": 响应不是对象"
    assert "code" in body and "message" in body, tag + ": 信封缺 code/message :: " + str(sorted(body))
    data = body.get("data")
    if expect_items is not None and isinstance(data, list):
        assert len(data) == expect_items, (
            tag + ": 条数 " + str(len(data)) + " 期望 " + str(expect_items)
        )
    return body


# ---------------------------------------------------------------
# a：7 处删净（源码级）
# ---------------------------------------------------------------
SLICE_FUNCS = frozenset({
    "list_voice_packs", "get_voice_pack", "validate_voice_pack", "validate_all_voice_packs",
    "get_story_health", "create_story_contract", "create_story_commit",
})

#: 仍在 getter 上的族（第 7 批：revision 4 + proseforge/anomalies 3）——与 S5 无关
NEXT_BATCH_FUNCS = frozenset({
    "adapt_revision_findings", "plan_revision", "execute_revision", "full_revision_run",
    "get_chapter_review_report", "get_all_anomalies", "apply_preview_slot",
})

#: S6 待删的 arc-check 7 处 + pipeline（本刀不动，留作 S6 的下限）
S6_FUNCS = frozenset({
    "run_arc_check", "check_physical_continuity", "check_emotional_continuity",
    "check_item_continuity", "check_promise_alignment", "check_thread_dormancy",
    "run_pipeline_review",
})

#: T-305 S5 删净 7 处后，creative.py 里 B 臂开关的余量（22 − 7）
# T-306 S6 再删 arc-check 6 + pipeline 2 共 8 处（15 − 8 ⇒ 7）。
# T-309 S7 删净最后 7 处 ⇒ 0（开关归零）。
REMAINING_LEGACY_SWITCHES = 0


def _assert_a_only_body(name: str, body: str) -> None:
    """S5 判据：函数体必须直连 CREATIVE，且**不得**再有 B 臂开关。

    单独抽成函数是为了让 test_f_source_guard_catches_reintroduced_b_arm 能拿假源码
    反向验证它真的会红（否则"源码断言"本身没有灵敏度）。
    """
    assert "CREATIVE." in body, name + " 没有直连 CREATIVE"
    assert "_CREATIVE_LEGACY_SQL_AB" not in body, name + " 仍有 B 臂开关（S5 应删净）:\n" + body


def test_a_seven_sites_collapsed_to_a_only() -> None:
    src = Path(creative_api.__file__).read_text(encoding="utf-8")

    # 单调守卫（与 t283/t287/t288/t289/t294/t295 同款）
    assert src.count("_creative_svc") == 0, (
        "S8 之后连 getter 的 def 都不许留（实为 " + str(src.count("_creative_svc")) + "）"
    )
    assert src.count("CREATIVE.") >= 66, (
        "直连点只许增不许减（T-295 收口时是 66，实为 " + str(src.count("CREATIVE.")) + "）"
    )
    assert src.count("if not _CREATIVE_LEGACY_SQL_AB:") == REMAINING_LEGACY_SWITCHES, (
        "B 臂开关只许降不许升（T-309 S7 开关归零 ⇒ 0，实为 "
        + str(src.count("if not _CREATIVE_LEGACY_SQL_AB:")) + "）"
    )
    assert src.count("if _svc is not None") == 0, (
        "getter 分支必须归零（实为 " + str(src.count("if _svc is not None")) + "）"
    )
    assert not hasattr(creative_api, "_creative_svc"), "S8 已删的本地解析点又回来了"

    tree = ast.parse(src)
    seen: Dict[str, int] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef) and node.name in SLICE_FUNCS:
            body = ast.get_source_segment(src, node) or ""
            seen[node.name] = body.count("_svc")
            _assert_a_only_body(node.name, body)
    assert set(seen) == SLICE_FUNCS, "本切片函数集合不符: " + str(sorted(set(seen) ^ SLICE_FUNCS))
    assert sum(seen.values()) == 0, "本切片函数里仍有 _svc 残留: " + str(seen)


def test_a_arc_check_and_pipeline_left_for_s6() -> None:
    """S6 的 7 处不在本刀：仍在、仍是 async、仍直连 CREATIVE。"""
    src = Path(creative_api.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    hit = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef) and node.name in S6_FUNCS:
            body = ast.get_source_segment(src, node) or ""
            hit.add(node.name)
            assert "CREATIVE." in body, node.name + " 没有直连 CREATIVE"
    assert hit == S6_FUNCS, "S6 函数没找齐: " + str(sorted(S6_FUNCS ^ hit))


def test_a_orphan_helper_removed() -> None:
    """零引用孤儿裁决：_safe_rows_to_dicts（S4）与 _safe_row_to_dict（S6）都必须不存在。

    S5 实测：_safe_row_to_dict 的唯一调用点就在已删的 _safe_rows_to_dicts 里，
    count 从 2 降到 1 = 只剩 def 自身 ⇒ S6 裁决连它一起删。
    所以本用例的断言方向由「已定义且要求保留」翻成「必须不存在」。
    """
    src = Path(creative_api.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)

    assert "_safe_rows_to_dicts" not in src, "零引用孤儿 _safe_rows_to_dicts 应已删除"
    assert "_safe_row_to_dict" not in src, "_safe_row_to_dict 零引用，S6 已裁决删除"

    names = {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    assert "_safe_row_to_dict" not in names, "_safe_row_to_dict 不许再被定义回来"
    assert "_safe_rows_to_dicts" not in names, "_safe_rows_to_dicts 不许再被定义回来"
    assert not hasattr(creative_api, "_safe_row_to_dict"), "模块上不该还挂得着这个孤儿"
    assert len(names & {"_convert_to_camel_case", "_to_camel_case"}) == 2, "row→camel 链不该受影响"


def test_a_compat_docstrings_no_longer_claim_two_arms() -> None:
    """S4 留下的债 2：compat 助手 docstring 的"两臂共用"必须改成"仅 A 臂"。"""
    src = Path(creative_api.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    checked = 0
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in (
            "_causality_compat_aliases", "_emotion_compat_aliases", "_voice_list_payload",
        ):
            doc = ast.get_docstring(node) or ""
            checked += 1
            assert "两臂共用" not in doc, node.name + " 的 docstring 仍写「两臂共用」:\n" + doc
            assert "仅 A 臂" in doc, node.name + " 的 docstring 没说明只剩 A 臂:\n" + doc
    assert checked == 3, "compat / payload 助手没找齐（命中 " + str(checked) + "）"


def test_a_voice_list_payload_still_called_by_a_arm() -> None:
    """本批唯一的"服务侧没有"的字段：count 由 _voice_list_payload 补齐，删 B 臂后必须仍在。

    源码级：list_voice_packs 的函数体里必须出现 _voice_list_payload 调用。
    """
    src = Path(creative_api.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)

    defined = any(
        isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == "_voice_list_payload"
        for n in ast.walk(tree)
    )
    assert defined, "_voice_list_payload 被误删了（count 就没处补了）"

    body = ""
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "list_voice_packs":
            body = ast.get_source_segment(src, node) or ""
    assert body, "list_voice_packs 没找到"
    assert "_voice_list_payload(CREATIVE.list_voice_packs())" in body, (
        "A 臂必须仍经助手组装（count 在这里补），实际函数体:\n" + body
    )


def test_a_last_batch_families_migrated() -> None:
    """第 7 批（revision 4 + proseforge/anomalies 3）已迁走：全文再无 getter 分支。"""
    src = Path(creative_api.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    hit = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef) and node.name in NEXT_BATCH_FUNCS:
            body = ast.get_source_segment(src, node) or ""
            hit += 1
            assert "_svc = _creative_svc()" not in body, (
                node.name + " 第 7 批（T-295）已迁走，不该再用 getter"
            )
            assert "CREATIVE." in body, node.name + " 没有直连 CREATIVE"
    assert hit == len(NEXT_BATCH_FUNCS), "未找到预期的已迁移函数（命中 " + str(hit) + "）"
    assert src.count("if _svc is not None") == 0, "creative 域已无 getter 分支（T-295 收口）"
    assert "B5 A/B 对照臂" not in src, "A/B 开关的说明注释已随 S8 删除"


def test_a_creative_local_is_thin_forward_only() -> None:
    src = Path(creative_local.__file__).read_text(encoding="utf-8")
    code_lines = [line for line in src.splitlines() if not line.strip().startswith("#")]
    for forbidden in ("SELECT ", "INSERT ", "UPDATE ", "DELETE ", "execute(", "get_standalone_db"):
        assert not any(forbidden in line for line in code_lines), (
            "creative_local 里出现了业务逻辑成分: " + forbidden
        )


# ---------------------------------------------------------------
# b：voice 读（list / packs/{id}）
# ---------------------------------------------------------------
def test_b_voice_list_absolute_and_flag_invariant(build_arm) -> None:
    arm = _one(build_arm, "voice_list")

    body = assert_contract(
        "voice/list",
        arm.request("GET", "/api/creative/voice/list"),
    )
    data = body["data"]
    assert body["code"] == 0
    assert set(body) == {"code", "message", "data"}, sorted(body)
    assert set(data) == {"pack_ids", "packs", "count"}, sorted(data)
    assert data["pack_ids"] == EXPECTED_PACK_IDS, data["pack_ids"]
    assert data["count"] == len(EXPECTED_PACK_IDS) == len(data["packs"]), "count == packs 长度"
    assert [p["pack_id"] for p in data["packs"]] == [
        "vp-bundle-protagonist", "vp-bundle-elder", "vp-hero", "vp-narrator",
    ], [p["pack_id"] for p in data["packs"]]


def test_b_voice_pack_by_id_absolute_and_flag_invariant(build_arm) -> None:
    arm = _one(build_arm, "voice_pack")

    body = assert_contract(
        "voice/packs/vp-narrator",
        arm.request("GET", "/api/creative/voice/packs/vp-narrator"),
    )
    assert body["data"]["pack_id"] == "vp-narrator"
    assert body["data"]["role_type"] == "narrator"
    assert body["data"]["tone"]["emotion_range"] == {"calm": 0.4}
    assert body["data"]["usage_policy"]["max_signature_lines_per_chapter"] == 2

    # 不存在的 id：code -1 + 同一句话（只剩一个活体，不再有第二路可比）
    miss = assert_contract(
        "voice/packs/vp-missing",
        arm.request("GET", "/api/creative/voice/packs/vp-missing"),
    )
    assert miss["code"] == -1 and miss["data"] is None


# ---------------------------------------------------------------
# c：voice 写（validate / validate-all）
# ---------------------------------------------------------------
def test_c_voice_validate_absolute_and_flag_invariant(build_arm) -> None:
    arm = _one(build_arm, "voice_validate")
    pack = {
        "pack_id": "vp-inline",
        "name": "内联包",
        "role_type": "",  # 必填缺失 ⇒ error
        "tone": {"emotion_range": {"calm": 1.2, "mystery": 0.3}},  # 越界 error + 未知键 warning
        "narration_levels": {"dialect_level": 4},
        "meme_policy": {"allowed_level": "extreme"},
    }
    body = assert_contract(
        "voice/validate",
        arm.request("POST", "/api/creative/voice/validate", {"pack": pack}),
    )
    data = body["data"]
    assert set(data) == {"pack_id", "is_valid", "errors", "warnings"}, sorted(data)
    assert data["pack_id"] == "vp-inline"
    assert data["is_valid"] is False
    assert [e["field"] for e in data["errors"]] == [
        "role_type", "tone.emotion_range.calm", "narration_levels.dialect_level",
    ]
    assert {w["field"] for w in data["warnings"]} == {
        "tone.emotion_range.mystery", "meme_policy.allowed_level",
    }
    assert all(set(e) == {"field", "message", "severity"} for e in data["errors"] + data["warnings"])


def test_c_voice_validate_all_absolute_and_flag_invariant(build_arm) -> None:
    arm = _one(build_arm, "voice_validate_all")
    body = assert_contract(
        "voice/validate-all",
        arm.request("POST", "/api/creative/voice/validate-all"),
    )
    data = body["data"]
    assert set(data) == {"total", "valid", "invalid", "results"}, sorted(data)
    assert data["total"] == 4
    assert data["valid"] == 1, "只有 narrator 合法"
    assert data["invalid"] == 3
    assert [r["pack_id"] for r in data["results"]] == [
        "vp-bundle-protagonist", "vp-bundle-elder", "vp-hero", "vp-narrator",
    ]
    assert set(data["results"][0]) == {"pack_id", "is_valid", "error_count", "warning_count"}
    assert sum(r["is_valid"] for r in data["results"]) == data["valid"]


# ---------------------------------------------------------------
# d：story health / contract / commit（+ 落库）
# ---------------------------------------------------------------
def test_d_story_health_absolute_and_flag_invariant(build_arm) -> None:
    arm = _one(build_arm, "story_health")
    body = assert_contract(
        "story/health",
        arm.request("GET", "/api/creative/story/health/" + str(NOVEL_ID)),
    )
    data = body["data"]
    assert data["contract_count"] == 3, "只数 contract_type='chapter'（ch4 是 scene，要排除）"
    assert data["commit_count"] == 2
    assert data["status"] == "FAIL"
    assert data["failures"] == ["空提交: ch2 word_count=0"]
    assert "3 个合同但只有 2 个提交 — 1 个章节未提交" in data["warnings"]
    assert "以下章节有合同但无提交: [3]" in data["warnings"]
    assert data["issues"] == data["failures"] + data["warnings"]

    # 另一本小说：干净库 ⇒ OK + 空数据提示
    empty = assert_contract(
        "story/health-empty",
        arm.request("GET", "/api/creative/story/health/" + str(OTHER_NOVEL_ID)),
    )
    assert empty["data"]["status"] == "OK"
    assert empty["data"]["contract_count"] == 0 and empty["data"]["commit_count"] == 0
    assert empty["data"]["failures"] == [] and empty["data"]["warnings"] == []
    assert empty["data"]["empty_hints"] == [
        "当前还没有合同（未开始写作流程）", "当前还没有提交（未开始写作流程）",
    ]


def test_d_story_contract_absolute_and_landing(build_arm, contract_llm) -> None:
    arm = _one(build_arm, "story_contract")
    payload = {
        "novel_id": NOVEL_ID,
        "chapter_no": CHAPTER_NO,
        "context_pack": {
            "prev_chapter_summary": {"chapter_no": 6, "summary": "雨开始下"},
            "characters": ["主角", "长老"],
            "foreshadowings": ["玉佩的裂纹"],
            "world_state": {"weather": "rain"},
        },
    }
    body = assert_contract(
        "story/contract",
        arm.request("POST", "/api/creative/story/contract", payload),
    )
    assert body["data"]["chapter_no"] == CHAPTER_NO
    assert body["data"]["chapter_title"] == "第七章 门口的雨"
    assert body["data"]["tension_target"] == 62
    assert body["data"]["active_characters"] == ["主角", "长老"]

    sql = (
        "SELECT novel_id, chapter_no, contract_type, contract_json FROM pf_story_contracts "
        "WHERE novel_id=? AND chapter_no=?"
    )
    landed = arm.rows(sql, (NOVEL_ID, CHAPTER_NO))
    assert len(landed) == 1, "contract 必须真的落库（唯一活体一行）"
    assert landed[0]["contract_type"] == "chapter"
    assert json.loads(landed[0]["contract_json"]) == body["data"], "落库内容 = 响应内容"
    assert contract_llm, "LLM 桩应被调到（否则测的是 fallback 合同，不是真路径）"


def test_d_story_commit_absolute_and_landing(build_arm) -> None:
    arm = _one(build_arm, "story_commit")
    payload = {
        "novel_id": NOVEL_ID,
        "chapter_no": CHAPTER_NO,
        "content": "他站在门口，雨很大。风把檐水吹成一条线。",
        "title": "第七章 门口的雨",
    }
    body = assert_contract(
        "story/commit",
        arm.request("POST", "/api/creative/story/commit", payload),
    )
    data = body["data"]
    assert set(data) == {"chapter_no", "title", "word_count", "events", "guard_summary"}, sorted(data)
    assert data["title"] == "第七章 门口的雨"
    assert data["chapter_no"] == CHAPTER_NO
    assert data["word_count"] == sum(1 for ch in payload["content"] if "\u4e00" <= ch <= "\u9fff")
    assert data["events"] == [] and data["guard_summary"] == {}

    sql = "SELECT chapter_no, commit_json FROM pf_story_commits WHERE novel_id=? AND chapter_no=?"
    landed = arm.rows(sql, (NOVEL_ID, CHAPTER_NO))
    assert len(landed) == 1, "commit 必须真的落库（唯一活体一行）"
    assert json.loads(landed[0]["commit_json"]) == data, "落库内容 = 响应内容"


# ---------------------------------------------------------------
# e：方向性 —— 记账代理 + 开库形态（S5 后 B 臂已无，开关 True 也必须走 CREATIVE）
# ---------------------------------------------------------------
CREATIVE_METHODS = {
    "list_voice_packs", "get_voice_pack", "validate_voice_pack", "validate_all_voice_packs",
    "story_health", "story_contract", "story_commit",
}


def _hit_all_seven(arm) -> None:
    assert arm.request("GET", "/api/creative/voice/list").status_code == 200
    assert arm.request("GET", "/api/creative/voice/packs/vp-narrator").status_code == 200
    assert arm.request("POST", "/api/creative/voice/validate",
                       {"pack": {"pack_id": "vp-x", "name": "x", "role_type": "narrator"}}).status_code == 200
    assert arm.request("POST", "/api/creative/voice/validate-all").status_code == 200
    assert arm.request("GET", "/api/creative/story/health/" + str(NOVEL_ID)).status_code == 200
    assert arm.request("POST", "/api/creative/story/contract",
                       {"novel_id": NOVEL_ID, "chapter_no": CHAPTER_NO}).status_code == 200
    assert arm.request("POST", "/api/creative/story/commit",
                       {"novel_id": NOVEL_ID, "chapter_no": CHAPTER_NO, "content": "方向"}).status_code == 200


@pytest.mark.parametrize("legacy_flag", [False, True])
def test_e_direction_all_seven_via_creative(build_arm, legacy_flag) -> None:
    """把任一处调用点改回内联写（绕过 CREATIVE）之后，只有这条会红。

    S5 的关键加强：legacy_flag=True 也必须 7 个方法全被调到 —— 这是"B 臂真的没了"的
    行为证据，而不只是源码文本里搜不到开关。
    """
    spy = _SpyCreative()
    db_calls: List[tuple] = []
    arm = build_arm("spy_" + str(legacy_flag), legacy_flag=legacy_flag, spy=spy, db_calls=db_calls)
    _hit_all_seven(arm)

    missing = CREATIVE_METHODS - set(spy.calls)
    assert not missing, (
        "_CREATIVE_LEGACY_SQL_AB=" + str(legacy_flag)
        + " 时没有直连这些 CREATIVE 方法（调用点被改回内联写了？）: " + str(sorted(missing))
    )
    inline = [c for c in db_calls if c == ()]
    assert inline == [], "不该走内联开库路径（无参 get_standalone_db 被调 " + str(len(inline)) + " 次）"
    assert [c for c in db_calls if c == ("app",)], "story 三处应经服务侧 get_standalone_db('app') 开库"
    # voice 四处纯文件加载，不开库
    assert db_calls.count(("app",)) <= 3, "story 只有三处开库，实际 " + str(db_calls.count(("app",)))


# ---------------------------------------------------------------
# f：灵敏度（反向验证的自动化形态）
# ---------------------------------------------------------------
def test_f_harness_catches_missing_count(build_arm) -> None:
    """删掉 voice/list 的 count ⇒ 必须红（本批唯一「服务侧没有」的字段）。"""
    arm = build_arm("sens_count", legacy_flag=True)
    good = arm.request("GET", "/api/creative/voice/list")
    body = good.json()
    stripped = dict(body)
    stripped["data"] = {k: v for k, v in body["data"].items() if k != "count"}
    with pytest.raises(AssertionError):
        assert_flag_invariant("drop-count", good, _StubResponse(stripped))


def test_f_harness_catches_value_drift(build_arm) -> None:
    arm = build_arm("sens_value", legacy_flag=True)
    good = arm.request("GET", "/api/creative/story/health/" + str(NOVEL_ID))
    body = good.json()
    drifted = json.loads(json.dumps(body))
    drifted["data"]["status"] = "OK"
    with pytest.raises(AssertionError):
        assert_flag_invariant("drift-status", good, _StubResponse(drifted))


def test_f_harness_catches_key_drift(build_arm) -> None:
    """键集合灵敏度：多一个键 / 少一个键都必须红（逐字段相等抓不到，只靠键集合断言）。"""
    arm = build_arm("sens_key", legacy_flag=True)
    good = arm.request("GET", "/api/creative/voice/packs/vp-narrator")
    body = good.json()

    extra = json.loads(json.dumps(body))
    extra["data"]["bogus_field"] = 1
    with pytest.raises(AssertionError):
        assert_flag_invariant("extra-key", good, _StubResponse(extra))

    dropped = json.loads(json.dumps(body))
    dropped["data"].pop("role_type")
    with pytest.raises(AssertionError):
        assert_flag_invariant("dropped-key", good, _StubResponse(dropped))


def test_f_source_guard_catches_reintroduced_b_arm() -> None:
    """灵敏度：把一段假 B 臂源码喂给 _assert_a_only_body ⇒ 必须红。

    没有这条，test_a_seven_sites_collapsed_to_a_only 的"函数体内无开关"就只是一句空话。
    """
    fake_b_arm = (
        '    if not _CREATIVE_LEGACY_SQL_AB:\n'
        '        return {"code": 0, "message": "success", "data": CREATIVE.list_voice_packs()}\n'
        '    return {"code": 0, "message": "success", "data": load_voice_packs()}\n'
    )
    with pytest.raises(AssertionError):
        _assert_a_only_body("fake_reintroduced", fake_b_arm)

    # 反向：A-only 的源码必须过
    _assert_a_only_body(
        "fake_a_only",
        '    return {"code": 0, "message": "success", "data": CREATIVE.list_voice_packs()}\n',
    )


# ---------------------------------------------------------------
# g：同步方法没被 await（任务书四条必读之二）
# ---------------------------------------------------------------
SYNC_VOICE_METHODS = ("list_voice_packs", "get_voice_pack", "validate_voice_pack", "validate_all_voice_packs")


def test_g_sync_voice_methods_are_not_awaited() -> None:
    src = Path(creative_api.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)

    for name in SYNC_VOICE_METHODS:
        assert ("await CREATIVE." + name) not in src, name + " 是同步方法，不许 await"

    # 逐函数 AST 复核：voice 四处内部不得出现任何 await
    checked = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef) and node.name in SYNC_VOICE_METHODS:
            checked += 1
            body = ast.get_source_segment(src, node) or ""
            assert "await " not in body, node.name + " 里出现了 await（同步服务方法会被 await 掉）:\n" + body
    assert checked == 4, "voice 四处没找齐（命中 " + str(checked) + "）"

    # story 三处相反：必须 await（服务侧是 async）
    story_checked = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef) and node.name in (
            "get_story_health", "create_story_contract", "create_story_commit",
        ):
            story_checked += 1
            body = ast.get_source_segment(src, node) or ""
            assert "await CREATIVE." in body, node.name + " 少了 await（会拿到 coroutine 而不是 dict）"
    assert story_checked == 3, "story 三处没找齐（命中 " + str(story_checked) + "）"


def test_g_sync_service_returns_dict_not_coroutine(voice_dir) -> None:
    """运行期形状：CREATIVE 侧同步返回 dict，awaitable 为假。"""
    result = creative_local.CREATIVE.list_voice_packs()
    assert not inspect.isawaitable(result), "list_voice_packs 返回了 awaitable —— 迁移时被 await 掉了？"
    assert isinstance(result, dict)
    assert set(result) == {"pack_ids", "packs"}, result.keys()
    assert result["pack_ids"] == EXPECTED_PACK_IDS
    assert len(result["packs"]) == 4

    # 端点把它组装成契约里的三键形状（count 补在这里，不在服务层）
    payload = creative_api._voice_list_payload(result)
    assert set(payload) == {"pack_ids", "packs", "count"}
    assert payload["count"] == len(EXPECTED_PACK_IDS) == len(payload["packs"])


def test_g_validate_helpers_are_sync(build_arm) -> None:
    """get_voice_pack / validate_* 同样是同步方法（走文件加载），端点不得 await。"""
    assert isinstance(creative_local.CREATIVE.get_voice_pack("vp-narrator"), dict)
    assert isinstance(creative_local.CREATIVE.validate_voice_pack({"pack_id": "p"}), dict)
    assert isinstance(creative_local.CREATIVE.validate_all_voice_packs(), dict)
    for fn, args in (
        (creative_local.CREATIVE.get_voice_pack, ("vp-narrator",)),
        (creative_local.CREATIVE.validate_voice_pack, ({"pack_id": "p"},)),
        (creative_local.CREATIVE.validate_all_voice_packs, ()),
    ):
        assert not inspect.isawaitable(fn(*args)), fn.__name__ + " 返回了 awaitable"


# ---------------------------------------------------------------
# h：端点边界矩阵（≥12 例，含 404 / 422 / 空体），开关两取值全等
# ---------------------------------------------------------------
ENDPOINT_MATRIX = [
    ("GET", "/api/creative/voice/list", None, 200),
    ("GET", "/api/creative/voice/packs/vp-narrator", None, 200),
    ("GET", "/api/creative/voice/packs/vp-hero", None, 200),
    ("GET", "/api/creative/voice/packs/vp-missing", None, 200),          # 业务未找到：code -1
    ("POST", "/api/creative/voice/validate", {"pack": {"pack_id": "p"}}, 200),
    ("POST", "/api/creative/voice/validate", {"pack": {}}, 200),          # 空包体
    ("POST", "/api/creative/voice/validate", {}, 422),                    # 缺 pack 字段
    ("POST", "/api/creative/voice/validate-all", None, 200),
    ("GET", "/api/creative/story/health/" + str(NOVEL_ID), None, 200),
    ("GET", "/api/creative/story/health/" + str(OTHER_NOVEL_ID), None, 200),
    ("GET", "/api/creative/story/health/notanint", None, 422),            # 路径参数类型不符
    ("POST", "/api/creative/story/contract", {"novel_id": NOVEL_ID, "chapter_no": CHAPTER_NO}, 200),
    ("POST", "/api/creative/story/commit", {"novel_id": NOVEL_ID, "chapter_no": CHAPTER_NO, "content": "雨"}, 200),
    ("GET", "/api/creative/voice/no-such-route", None, 404),              # 真 404
]


def test_h_endpoint_matrix(build_arm) -> None:
    assert len(ENDPOINT_MATRIX) >= 12, "边界矩阵不足 12 例"
    arm = _one(build_arm, "matrix")
    for method, path, payload, expected in ENDPOINT_MATRIX:
        r = arm.request(method, path, payload)
        tag = method + " " + path + " -> " + str(expected)
        assert r.status_code == expected, tag + " :: " + r.text[:300]

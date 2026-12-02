"""T-045A：只读领域工具端点 POST /api/agent/tools/{tool_name}。

只测端点契约与门禁接线：
  · 五个工具都打在**真库真表**上（conftest 已把 DATABASE_PATH 指向临时目录，不连生产库）；
  · 被拒路径断言「零数据访问」——把领域查询换成会抛异常的替身，被拒时它一次都不该被调用；
  · 审计：放行与被拒各留一条记录（tool_audit_log）。
"""
from __future__ import annotations

import asyncio
import json
import sqlite3

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import agent as agent_api
from app.core import agent_runtime as ar
from app.core.paths import DATABASE_PATH

NOVEL_ID = "t045a-novel-1"
EMPTY_NOVEL_ID = "t045a-novel-empty"
LONG_CHAPTER_ID = "t045a-ch-2"
LONG_CHARS = 600

# T-087：大纲真相在**文件**里（OutlineManager），本文件的大纲夹具改为真写一份文件。
OUTLINE_TITLE = "梨山食记·总纲"
OUTLINE_CONTENT = (
    "标题：梨山食记\n"
    "第一章 开梨\n"
    "阿梨在梨山开了一间梨膏铺。\n"
    "第二章 收梨\n"
    "霜降那天，第一锅梨膏出锅。"
)


@pytest.fixture(scope="module", autouse=True)
def _real_schema_and_rows(tmp_path_factory):
    """建真表 + 造真数据（临时库/临时数据目录内），模块结束后不留核对负担。"""
    from app.core.database import init_db
    from app.core.tool_audit import ToolAuditLog

    asyncio.run(init_db())
    asyncio.run(ToolAuditLog.ensure_table())

    conn = sqlite3.connect(str(DATABASE_PATH))
    try:
        cur = conn.cursor()
        for novel in (NOVEL_ID, EMPTY_NOVEL_ID):
            cur.execute("DELETE FROM chapters WHERE novel_id = ?", (novel,))
            cur.execute("DELETE FROM characters WHERE novel_id = ?", (novel,))
            cur.execute("DELETE FROM pf_outline_versions WHERE novel_id = ?", (novel,))
            cur.execute("DELETE FROM novels WHERE id = ?", (novel,))
        cur.execute(
            "INSERT INTO novels (id, title, description, genre, tags, status, word_count,"
            " author, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (NOVEL_ID, "梨山食记", "关于梨的短篇", "美食", "[]", "draft", 1200,
             "测试作者", "2026-01-01T00:00:00", "2026-01-02T00:00:00"),
        )
        cur.execute(
            "INSERT INTO novels (id, title, description, genre, tags, status, word_count,"
            " author, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (EMPTY_NOVEL_ID, "空本子", "没有章节的作品", "其他", "[]", "draft", 0,
             "测试作者", "2026-01-01T00:00:00", "2026-01-01T00:00:00"),
        )
        cur.execute(
            "INSERT INTO chapters (id, novel_id, title, content, chapter_number, word_count,"
            " status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            ("t045a-ch-1", NOVEL_ID, "第一章 开梨", "梨最好食。", 1, 6, "draft",
             "2026-01-01T00:00:00", "2026-01-01T00:00:00"),
        )
        cur.execute(
            "INSERT INTO chapters (id, novel_id, title, content, chapter_number, word_count,"
            " status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (LONG_CHAPTER_ID, NOVEL_ID, "第二章 长文", "长" * LONG_CHARS, 2, LONG_CHARS,
             "draft", "2026-01-01T00:00:00", "2026-01-01T00:00:00"),
        )
        cur.execute(
            "INSERT INTO characters (novel_id, name, alias, description) VALUES (?,?,?,?)",
            (NOVEL_ID, "阿梨", "梨子", "主角"),
        )
        # T-087：这条「当前版」是**假数据**——pf_outline_versions 全仓无写入者。
        # 故意留着，用来证明读取方已改走大纲文件：新断言要求它不得出现在出参里。
        cur.execute(
            "INSERT INTO pf_outline_versions (novel_id, version_no, outline_json, is_current)"
            " VALUES (?,?,?,?)",
            (NOVEL_ID, 3, json.dumps({"beats": ["开篇", "转折"]}, ensure_ascii=False), 1),
        )
        conn.commit()
    finally:
        conn.close()

    # 大纲真身：把 OutlineManager 的 DATA_DIR 指到临时目录，用它自己的写入口真写一份
    from app.services.proseforge.outline import outline_manager as outline_manager_module

    data_dir = tmp_path_factory.mktemp("t045a-outline-data")
    original_data_dir = outline_manager_module.DATA_DIR
    outline_manager_module.DATA_DIR = data_dir
    manager = outline_manager_module.OutlineManager(NOVEL_ID)
    manager.workspace_dir.mkdir(parents=True, exist_ok=True)
    (manager.workspace_dir / "registry.json").write_text(
        json.dumps({"active_slot": "slot_001", "slots": [{"id": "slot_001", "status": "active"}]},
                   ensure_ascii=False),
        encoding="utf-8",
    )
    written = asyncio.run(manager.add_outline(content=OUTLINE_CONTENT, title=OUTLINE_TITLE, genre="美食"))
    assert written.get("status") == "ok", f"夹具必须真写成功大纲文件: {written}"

    yield

    outline_manager_module.DATA_DIR = original_data_dir
    conn = sqlite3.connect(str(DATABASE_PATH))
    try:
        cur = conn.cursor()
        for novel in (NOVEL_ID, EMPTY_NOVEL_ID):
            cur.execute("DELETE FROM chapters WHERE novel_id = ?", (novel,))
            cur.execute("DELETE FROM characters WHERE novel_id = ?", (novel,))
            cur.execute("DELETE FROM pf_outline_versions WHERE novel_id = ?", (novel,))
            cur.execute("DELETE FROM novels WHERE id = ?", (novel,))
        conn.commit()
    finally:
        conn.close()


@pytest.fixture()
def client():
    mini = FastAPI()
    # 与 main.py:1505 逐位一致：路由自带 /agent 段，挂载前缀只有 /api
    mini.include_router(agent_api.agent_router, prefix="/api")
    return TestClient(mini)


def _call(client, tool: str, **body):
    return client.post(f"/api/agent/tools/{tool}", json=body).json()


def _forbid_query(monkeypatch, tool: str):
    """把领域查询换成会炸的替身：被拒路径一旦触达它，测试立刻红。"""
    def _boom(*_args, **_kwargs):
        raise AssertionError(f"{tool} 被拒时不得执行任何领域查询")

    monkeypatch.setitem(agent_api.DOMAIN_READ_TOOLS[tool], "handler", _boom)


def test_五个只读工具都返回真实结构(client):
    """a) 正常放行：五个工具各返回真库里的真数据。"""
    novels = _call(client, "novels.list", keyword="梨山食记")
    assert novels["allowed"] is True and novels["code"] == 0
    assert novels["data"]["tier"] == "global"
    assert novels["data"]["permission_level"] == "READ"
    assert novels["data"]["count"] == len(novels["data"]["items"]) == 1
    assert novels["data"]["items"][0]["id"] == NOVEL_ID
    assert novels["data"]["items"][0]["title"] == "梨山食记"

    chapters = _call(client, "chapters.list", novel_id=NOVEL_ID)
    assert chapters["allowed"] is True
    assert chapters["data"]["count"] == 2
    assert [c["id"] for c in chapters["data"]["items"]] == ["t045a-ch-1", LONG_CHAPTER_ID]
    assert "content" not in chapters["data"]["items"][0], "章节列表不带正文"

    chapter = _call(client, "chapter.read", chapter_id="t045a-ch-1")
    assert chapter["allowed"] is True
    assert chapter["data"]["count"] == 1 and chapter["data"]["found"] is True
    assert chapter["data"]["chapter"]["title"] == "第一章 开梨"
    assert chapter["data"]["chapter"]["content"] == "梨最好食。"
    assert chapter["data"]["chapter"]["truncated"] is False
    assert set(chapter["data"]["chapter"]) == {
        "id", "novel_id", "title", "chapter_number", "word_count", "status",
        "content", "truncated", "content_chars", "total_chars", "max_chars",
    }, "只透出可信字段（不带上游 SELECT * 按位取错的 created_at/summary）"

    # T-087：大纲改读**文件**真身。pf_outline_versions 里那条 version_no=3 的假数据
    # 一条都不该出现（旧断言要求它出现，正是本任务要修的「读者读一张没人写的表」）。
    outline = _call(client, "outline.current", novel_id=NOVEL_ID)
    assert outline["allowed"] is True
    assert outline["data"]["count"] == 1
    item = outline["data"]["items"][0]
    assert item["is_current"] is True
    assert item["version_no"] == 1, "文件里没有历史版本 ⇒ 当前版本号 1"
    assert item["title"] == OUTLINE_TITLE
    assert item["outline"]["content"] == OUTLINE_CONTENT
    assert "梨膏铺" in item["outline"]["content"], "读到的必须是文件里的真内容"
    assert item["outline"] != {"beats": ["开篇", "转折"]}, "表里的假当前版不得再出现"
    assert item["novel_id"] == NOVEL_ID and item["truncated"] is False

    characters = _call(client, "characters.list", novel_id=NOVEL_ID)
    assert characters["allowed"] is True
    assert characters["data"]["count"] == 1
    assert characters["data"]["items"][0]["name"] == "阿梨"


def test_空数据返回空数组与count_0(client):
    """d) novel 没有章节 → count 0 + 空数组，不报错也不造假数据。"""
    chapters = _call(client, "chapters.list", novel_id=EMPTY_NOVEL_ID)
    assert chapters["allowed"] is True
    assert chapters["data"]["count"] == 0
    assert chapters["data"]["items"] == []

    characters = _call(client, "characters.list", novel_id=EMPTY_NOVEL_ID)
    assert characters["allowed"] is True
    assert characters["data"]["count"] == 0 and characters["data"]["items"] == []

    outline = _call(client, "outline.current", novel_id=EMPTY_NOVEL_ID)
    assert outline["allowed"] is True
    assert outline["data"]["count"] == 0 and outline["data"]["items"] == []
    assert outline["data"]["found"] is False
    assert "该作品还没有大纲" in outline["data"]["message"]
    assert "梨膏铺" not in json.dumps(outline["data"], ensure_ascii=False), "空态不得编造任何内容"

    missing = _call(client, "chapter.read", chapter_id="t045a-not-exist")
    assert missing["allowed"] is True
    assert missing["data"]["count"] == 0 and missing["data"]["found"] is False
    assert missing["data"]["chapter"] is None


def _force_tier_denied(monkeypatch):
    """把单一决策点上的档位判定压成「一律不放行」。

    T-045B-1 之后这 5 个只读领域工具已登记进注册表，孵化 / 创作两档的 ceiling 都由注册表
    派生出它们（这正是本任务要的结果），所以「档位拒绝」不再能靠 profile 触发。本替身只
    替换判定结果，拒绝路径本身（结构化 tier_denied + 零数据访问 + 审计）继续被钉住。
    """
    monkeypatch.setattr(ar, "is_key_allowed", lambda _tier, _name: False)


def test_被拒_档位门禁拒绝且零数据访问(client, monkeypatch):
    """b-1) 门禁判死 → 结构化 tier_denied，领域查询一次都不跑。"""
    _force_tier_denied(monkeypatch)
    _forbid_query(monkeypatch, "novels.list")
    resp = client.post("/api/agent/tools/novels.list", json={"profile": "lzh-creative"})
    body = resp.json()
    assert resp.status_code == 200, "拒绝是结构化结论，不是 HTTP 错误"
    assert body["allowed"] is False
    assert body["error_code"] == "tier_denied"
    # T-180：界面/模型只看到中性人话；内部原因（档位标签/工具名）进 data.reason 与日志
    assert body["message"] == agent_api.DENY_BLOCKED_MESSAGE
    assert "无权调用" in body["data"]["reason"] and "创作 AI" in body["data"]["reason"]
    assert body["data"]["tier"] == "creative"

    _forbid_query(monkeypatch, "chapter.read")
    denied = _call(client, "chapter.read", profile="lzh-incubate", chapter_id="t045a-ch-1")
    assert denied["allowed"] is False and denied["error_code"] == "tier_denied"


def test_d26_工作区限定作品_读放行_写仍被拒且零数据访问(client):
    """b-2) D-26（用户裁定）：作品范围围栏只约束**写**。

    读（chapters.list）：跨项目放行 —— 用户原话「孵化项目以外的只能查看」；
    写（save_chapter_content）：落在限定作品之外 ⇒ 拒绝，且理由说清"只能修改当前项目"。
    """
    from types import SimpleNamespace

    policy = {
        "mutation_gate_mode": "always_ask",
        "plan_approval_enforced": True,
        "audit_logging_enabled": True,
        "allow_terminal": False,
        "autonomous_whitelist": [],
        "capabilities": {},
        "access_mode": "read_only",
        "workspace_root": "",
        "workspace_novel_id": "another-novel",
    }
    import app.core.agent_runtime as _ar

    # 读：跨项目放行
    monkeypatch_free_read = _ar.workspace_fence_denial(
        "chapters.list", {"novel_id": NOVEL_ID},
        SimpleNamespace(tier="incubation", novel_id=None),
        enforce_session_scope=True, permission_level="READ",
    )
    assert monkeypatch_free_read is None, monkeypatch_free_read

    # 写：目标作品 ≠ 限定作品 ⇒ 拒（同一句人话：只能修改当前项目的内容）
    saved = _ar._load_runtime_policy
    _ar._load_runtime_policy = lambda _tier: (dict(policy), True)
    try:
        denied = _ar.workspace_fence_denial(
            "save_chapter_content", {"novel_id": NOVEL_ID, "content": "越界正文"},
            SimpleNamespace(tier="incubation", novel_id=None),
            enforce_session_scope=True, permission_level="WRITE",
        )
    finally:
        _ar._load_runtime_policy = saved
    assert denied is not None, "写别的作品必须被拒"
    assert denied["code"] == "workspace_scope_denied"
    assert "当前孵化 / 创作的是作品 another-novel" in denied["message"]

    # 同一个门放行的只读工具仍可正常查询（拒绝是按参数判定，不是整体打死）
    ok = _call(client, "novels.list", keyword="梨山食记")
    assert ok["allowed"] is True and ok["data"]["count"] >= 1


def test_未知工具名返回404而不是500(client):
    """c) 未知工具名 → 明确 allowed:false + 404，绝不 500。"""
    resp = client.post("/api/agent/tools/novels.delete", json={})
    assert resp.status_code == 404
    body = resp.json()
    assert body["allowed"] is False and body["error_code"] == "unknown_tool"
    assert "未知工具" in body["message"]
    assert "novels.list" in body["data"]["available"]


def test_未登记profile按拒绝处理(client):
    """门禁上下文不合法 → 结构化拒绝（不是 500，也不是静默放行）。"""
    resp = client.post("/api/agent/tools/novels.list", json={"profile": "whatever"})
    body = resp.json()
    assert resp.status_code == 403
    assert body["allowed"] is False and body["error_code"] == "unknown_profile"
    assert "未登记的 profile" in body["message"]


def test_缺必填入参返回400(client):
    """入参显式：缺 novel_id 不查询，直接结构化拒绝。"""
    resp = client.post("/api/agent/tools/chapters.list", json={})
    body = resp.json()
    assert resp.status_code == 400
    assert body["allowed"] is False and body["error_code"] == "missing_argument"
    assert "novel_id" in body["message"]


def test_超长正文截断并明确标注(client):
    """e) chapter.read 超长正文 → truncated=True + total_chars/max_chars 可核对。"""
    body = _call(client, "chapter.read", chapter_id=LONG_CHAPTER_ID, max_chars=100)
    assert body["allowed"] is True
    chapter = body["data"]["chapter"]
    assert body["data"]["truncated"] is True
    assert len(chapter["content"]) == 100
    assert chapter["content_chars"] == 100
    assert chapter["total_chars"] == LONG_CHARS == body["data"]["total_chars"]
    assert chapter["max_chars"] == 100

    # 默认上限（50000）下同一章不截断：截断判定来自长度，不是写死
    full = _call(client, "chapter.read", chapter_id=LONG_CHAPTER_ID)
    assert full["data"]["truncated"] is False
    assert full["data"]["chapter"]["total_chars"] == LONG_CHARS


def test_放行与被拒各留一条审计(client, monkeypatch):
    """f) 审计：放行一条（success=1）+ 被拒一条（success=0），都带工具名与会话。"""
    from app.core.tool_audit import ToolAuditLog

    session_id = "t045a-audit-session"
    allowed = _call(client, "novels.list", session_id=session_id, keyword="梨山食记")
    assert allowed["allowed"] is True

    _forbid_query(monkeypatch, "novels.list")
    _force_tier_denied(monkeypatch)
    denied = _call(client, "novels.list", session_id=session_id, profile="lzh-creative")
    assert denied["allowed"] is False

    rows = asyncio.run(ToolAuditLog.query(session_id=session_id, limit=10))
    assert len(rows) == 2, rows
    by_success = {row["success"]: row for row in rows}
    assert set(by_success) == {True, False}
    assert all(row["tool_name"] == "novels.list" for row in rows)
    # 放行那条记权限档裁决出的 READ；被拒那条是**档位门禁**判死的，记 "TIER"
    # （T-089 起审计跟着门禁裁决走，不再写死 READ —— 写死就等于替提权路径背书）。
    assert by_success[True]["permission_level"] == "READ", rows
    assert by_success[False]["permission_level"] == "TIER", rows
    assert by_success[True]["error"] is None
    assert "无权调用" in (by_success[False]["error"] or "")

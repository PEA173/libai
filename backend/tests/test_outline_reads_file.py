"""T-087：AI 读大纲走**文件**真身（OutlineManager），不再读没人写的 pf_outline_versions。

反向验证：本文件同时往 pf_outline_versions 塞一条 is_current=1 的「假当前版」。
把实现改回「读表」，下面这些断言会立刻红 —— 假数据出现、文件里的真内容消失。

口径（裁定 A）：大纲的唯一真相是文件
  <DATA_DIR>/proseforge/<novel_id>/workspace/<slot>/outlines/<outline_id>.json
"""
from __future__ import annotations

import asyncio
import json
import sqlite3

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import agent as agent_api
from app.core.paths import DATABASE_PATH
from app.services.proseforge.outline import outline_manager as outline_manager_module

NOVEL_ID = "t087-novel-file"
EMPTY_NOVEL_ID = "t087-novel-empty"

OUTLINE_TITLE = "霜降梨膏·总纲"
OUTLINE_CONTENT = (
    "标题：霜降梨膏\n"
    "第一章 开梨\n"
    "阿梨在梨山开了一间梨膏铺，霜降那天熬出第一锅。\n"
    "第二章 收梨\n"
    "老主顾排队到了山门外。"
)
# 表里那条假数据（谁也没写过它，但旧实现把它当真相）
FAKE_TABLE_OUTLINE = {"beats": ["库里造假的节拍"]}


@pytest.fixture()
def outline_files(tmp_path, monkeypatch):
    """把 OutlineManager 的 DATA_DIR 指到临时目录，用它自己的写入口真写一份大纲。"""
    monkeypatch.setattr(outline_manager_module, "DATA_DIR", tmp_path)
    manager = outline_manager_module.OutlineManager(NOVEL_ID)
    manager.workspace_dir.mkdir(parents=True, exist_ok=True)
    (manager.workspace_dir / "registry.json").write_text(
        json.dumps(
            {"active_slot": "slot_001", "slots": [{"id": "slot_001", "status": "active"}]},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    written = asyncio.run(
        manager.add_outline(content=OUTLINE_CONTENT, title=OUTLINE_TITLE, genre="美食")
    )
    assert written.get("status") == "ok", written
    return manager


@pytest.fixture(scope="module", autouse=True)
def _registry_tools():
    """注册表默认只有 5 个内置工具；V10 全量（含 list_outline_versions）要显式初始化。"""
    from app.core.agent_tool_registry import initialize_v10_tools

    initialize_v10_tools()


@pytest.fixture()
def client():
    mini = FastAPI()
    mini.include_router(agent_api.agent_router, prefix="/api")
    return TestClient(mini)


@pytest.fixture()
def fake_table_row():
    """往 pf_outline_versions 塞一条「当前版」，用完删掉。"""
    from app.core.database import init_db

    asyncio.run(init_db())
    conn = sqlite3.connect(str(DATABASE_PATH))
    try:
        cur = conn.cursor()
        cur.execute("DELETE FROM pf_outline_versions WHERE novel_id = ?", (NOVEL_ID,))
        cur.execute(
            "INSERT INTO pf_outline_versions (novel_id, version_no, outline_json, is_current)"
            " VALUES (?,?,?,?)",
            (NOVEL_ID, 9, json.dumps(FAKE_TABLE_OUTLINE, ensure_ascii=False), 1),
        )
        conn.commit()
    finally:
        conn.close()

    def _cleanup():
        conn2 = sqlite3.connect(str(DATABASE_PATH))
        try:
            conn2.execute("DELETE FROM pf_outline_versions WHERE novel_id = ?", (NOVEL_ID,))
            conn2.commit()
        finally:
            conn2.close()

    yield _cleanup
    _cleanup()


def _call(client, tool: str, **body):
    return client.post(f"/api/agent/tools/{tool}", json=body).json()


def test_outline_current_读到文件大纲真身(client, outline_files, fake_table_row):
    """文件里有大纲 ⇒ 返回真实标题与正文片段；表里的假当前版一条都不出现。"""
    body = _call(client, "outline.current", novel_id=NOVEL_ID)
    assert body["allowed"] is True
    data = body["data"]
    assert data["count"] == 1 and data["found"] is True
    item = data["items"][0]
    assert item["title"] == OUTLINE_TITLE
    assert item["outline"]["content"] == OUTLINE_CONTENT
    assert "梨膏铺" in item["outline"]["content"], "必须是文件里的真内容"
    assert item["novel_id"] == NOVEL_ID
    assert item["is_current"] is True and item["version_no"] == 1
    assert item["truncated"] is False and item["total_chars"] == len(OUTLINE_CONTENT)
    assert data["items"][0]["outline"] != FAKE_TABLE_OUTLINE
    assert "库里造假的节拍" not in json.dumps(data, ensure_ascii=False), "读表的实现会把它带出来"


def test_空作品返回count_0与明确说明且不编内容(client, outline_files):
    """没有大纲的作品 ⇒ count 0 + 「该作品还没有大纲」，不含任何编造内容。"""
    body = _call(client, "outline.current", novel_id=EMPTY_NOVEL_ID)
    assert body["allowed"] is True
    data = body["data"]
    assert data["count"] == 0 and data["items"] == [] and data["found"] is False
    assert "该作品还没有大纲" in data["message"]
    dumped = json.dumps(data, ensure_ascii=False)
    assert "梨膏铺" not in dumped and "霜降梨膏" not in dumped


def test_超长大纲按上限截断并标注(client, outline_files):
    body = _call(client, "outline.current", novel_id=NOVEL_ID, max_chars=5)
    data = body["data"]
    assert data["truncated"] is True
    assert data["items"][0]["outline"]["content"] == OUTLINE_CONTENT[:5]
    assert data["total_chars"] == len(OUTLINE_CONTENT)
    assert data["items"][0]["max_chars"] == 5


def test_越界novel_id不读任何文件(client, outline_files):
    """novel_id 带 ../ ⇒ 判不合法、零文件读取（不靠路径拼接去碰别的目录）。"""
    body = _call(client, "outline.current", novel_id="../../etc")
    assert body["allowed"] is True
    data = body["data"]
    assert data["count"] == 0 and data["items"] == []
    assert "不合法" in data["message"]


def test_保留的AI工具list_outline_versions也读文件(outline_files):
    """agent_tool_registry 的 list_outline_versions 同样读文件（只出清单，不含正文）。"""
    from app.core.agent_tool_registry import AgentToolRegistry

    result = asyncio.run(
        AgentToolRegistry.execute_tool("list_outline_versions", {"novel_id": NOVEL_ID})
    )
    assert result["success"] is True, result
    rows = result["data"]
    assert isinstance(rows, list) and len(rows) == 1, rows
    row = rows[0]
    assert row["title"] == OUTLINE_TITLE
    assert row["is_current"] is True and row["version_no"] == 1
    assert "content" not in row, "清单不带正文（正文由 outline.current 负责）"


def test_保留的AI工具同样拒绝越界novel_id(outline_files):
    from app.core.agent_tool_registry import AgentToolRegistry

    result = asyncio.run(
        AgentToolRegistry.execute_tool("list_outline_versions", {"novel_id": "../../etc"})
    )
    assert result["success"] is False
    assert "不合法" in str(result.get("error") or "")

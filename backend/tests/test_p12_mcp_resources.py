"""P1-2：MCP 预设工具 + 资源浏览器（resources / resource templates）回归测试。

覆盖四件事：
  1. 第一方预设服务端 `sqlite_story_db` 真的能按 MCP 协议提供工具/资源/模板；
  2. `mcp_list_resource_templates` 走真实会话拿到模板；
  3. 资源读取结果被转成文档视图（文本/二进制/错误/截断），不是原始 JSON；
  4. MCP 配置变更后，受管 profile 重渲染并让常驻内核「下一轮重建」。
"""

import json
import sqlite3
from pathlib import Path

import pytest

from app.core import mcp_story_db_server
from app.api.mcp import _resource_read_view, RESOURCE_READ_MAX_CHARS


@pytest.fixture()
def story_db(tmp_path, monkeypatch):
    """建一份带真实表结构的临时 app.db，并把 DATA 根指过去。"""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    db_path = data_dir / "app.db"
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(
            "CREATE TABLE novels (id TEXT PRIMARY KEY, title TEXT, description TEXT, genre TEXT, "
            "status TEXT, word_count INTEGER, author TEXT, updated_at TEXT)"
        )
        conn.execute(
            "CREATE TABLE characters (id INTEGER PRIMARY KEY, novel_id TEXT, name TEXT, alias TEXT, "
            "description TEXT, personality TEXT)"
        )
        conn.execute(
            "CREATE TABLE foreshadowings (id INTEGER PRIMARY KEY, novel_id TEXT, title TEXT, description TEXT, "
            "category TEXT, recovery_level TEXT, plant_chapter TEXT, resolve_chapter TEXT, status TEXT, priority INTEGER)"
        )
        conn.execute(
            "CREATE TABLE chapters (chapter_number INTEGER, title TEXT, word_count INTEGER, status TEXT, "
            "updated_at TEXT, novel_id TEXT)"
        )
        conn.execute(
            "INSERT INTO novels VALUES ('n1', '测试作品', '简介一段', '玄幻', 'ongoing', 12345, '作者', '2026-01-01')"
        )
        conn.execute(
            "INSERT INTO characters VALUES (1, 'n1', '林舟', '小舟', '主角', '谨慎')"
        )
        conn.execute(
            "INSERT INTO foreshadowings VALUES (1, 'n1', '断剑', '旧剑埋下伏笔', 'mainline', 'A', '第1章', '第9章', 'planted', 5)"
        )
        conn.execute(
            "INSERT INTO chapters VALUES (1, '第1章 出发', 2500, 'draft', '2026-01-02', 'n1')"
        )
    monkeypatch.setenv("LIZUI_DATA_DIR", str(data_dir))
    return data_dir


def test_story_db_tools_execute_against_real_tables(story_db):
    chars = mcp_story_db_server._handle_query_character_db({"novel_id": "n1", "keyword": "林"})
    text = chars["content"][0]["text"]
    assert "林舟" in text and "谨慎" in text

    links = mcp_story_db_server._handle_query_causality_graph({"novel_id": "n1"})
    assert "断剑" in links["content"][0]["text"]

    chapters = mcp_story_db_server._handle_query_chapter_records({"novel_id": "n1", "limit": 2})
    payload = json.loads(chapters["content"][0]["text"])
    assert payload["count"] == 1
    assert payload["chapters"][0]["title"] == "第1章 出发"

    missing = mcp_story_db_server._handle_query_character_db({"novel_id": ""})
    assert missing.get("isError") is True


def test_story_db_resources_and_templates(story_db):
    listing = mcp_story_db_server._handle_list_resources()
    assert listing["resources"][0]["uri"] == "story://novel/n1/overview"

    read = mcp_story_db_server._handle_read_resource("story://novel/n1/characters")
    markdown = read["contents"][0]["text"]
    assert "测试作品" in markdown and "林舟" in markdown

    templates = mcp_story_db_server.RESOURCE_TEMPLATES
    assert any(t["uriTemplate"] == "story://novel/{novel_id}/chapters" for t in templates)

    with pytest.raises(ValueError):
        mcp_story_db_server._parse_story_uri("story://novel/n1")


def test_resource_read_view_is_structured_document():
    view = _resource_read_view(
        {"contents": [{"uri": "story://x", "mimeType": "text/markdown", "text": "# 标题\n正文"}]},
        "story://x",
    )
    assert view["ok"] is True
    assert view["documents"][0]["text"].startswith("# 标题")
    assert view["documents"][0]["is_binary"] is False

    binary = _resource_read_view(
        {"contents": [{"uri": "file://a.png", "mimeType": "image/png", "blob": "QUJD"}]},
        "file://a.png",
    )
    assert binary["documents"][0]["is_binary"] is True
    assert binary["documents"][0]["text"] == ""

    failed = _resource_read_view({"error": "服务未连接"}, "story://x")
    assert failed["ok"] is False
    assert "服务未连接" in failed["message"]

    huge = _resource_read_view(
        {"contents": [{"uri": "story://big", "text": "字" * (RESOURCE_READ_MAX_CHARS + 5)}]},
        "story://big",
    )
    assert huge["documents"][0]["truncated"] is True
    assert len(huge["documents"][0]["text"]) == RESOURCE_READ_MAX_CHARS


def test_preset_catalog_is_honest_about_availability():
    from app.core.mcp_tools import MCP_PRESET_CATALOG

    by_id = {item["id"]: item for item in MCP_PRESET_CATALOG}
    assert by_id["sqlite_story_db"]["available"] is True
    assert by_id["sqlite_story_db"]["args"] == ["-m", "app.core.mcp_story_db_server"]
    for preset_id in ("web_research_fetcher", "filesystem_doc_bridge", "wechat_article_sync"):
        assert by_id[preset_id]["available"] is False
        assert by_id[preset_id]["unavailable_reason"]


@pytest.mark.asyncio
async def test_mount_unavailable_preset_refuses_without_spawning():
    from app.core.mcp_tools import _mcp_mount_preset

    result = await _mcp_mount_preset("web_research_fetcher")
    assert result["success"] is False
    assert result.get("unavailable") is True
    assert "不可直接挂载" in result["error"]


@pytest.mark.asyncio
async def test_mount_sqlite_preset_real_session(story_db):
    """真挂载：起子进程 → MCP 握手 → tools/resources/templates 都拿得到 → 清理干净。"""
    import os
    import sys

    from app.core.mcp_manager import get_mcp_manager
    from app.core.mcp_storage import delete_single_server_config, load_mcp_configs
    from app.core.mcp_tools import _mcp_add_server, _mcp_list_resource_templates, _get_proxy

    backend_dir = Path(__file__).resolve().parent.parent
    server = "p12_story_db_probe"
    env = json.dumps({
        "PYTHONPATH": str(backend_dir),
        "LIZUI_DATA_DIR": str(story_db),
    })
    manager = get_mcp_manager()

    try:
        added = await _mcp_add_server(
            name=server,
            transport_type="stdio",
            command=sys.executable,
            args=json.dumps(["-m", "app.core.mcp_story_db_server"]),
            env=env,
        )
        assert added["success"] is True, added
        assert added["persisted"] is True
        assert server in load_mcp_configs()

        session = manager.get_server(server)
        assert session is not None
        tools = await session.list_tools()
        assert {t.name for t in tools} == {
            "query_character_db", "query_causality_graph", "query_chapter_records"
        }

        resources = await session.list_resources()
        assert resources and resources[0].uri.startswith("story://novel/")

        templates = await session.list_resource_templates()
        assert any(t.uri_template.endswith("/chapters") for t in templates)

        tool_templates = await _mcp_list_resource_templates(server)
        assert tool_templates["success"] is True
        assert tool_templates["templates"]

        called = await session.call_tool("query_character_db", {"novel_id": "n1"})
        assert "林舟" in called["content"][0]["text"]

        read = await session.read_resource("story://novel/n1/overview")
        assert "测试作品" in read["contents"][0]["text"]
    finally:
        await _get_proxy().unregister_server_tools(server)
        await manager.remove_server(server)
        delete_single_server_config(server)


def test_sync_mcp_to_dsh_bumps_generation_only_on_change(tmp_path, monkeypatch):
    from app.core import dsh_profile, dsh_resident, mcp_dsh_sync

    home = tmp_path / "dsh-home"
    for name in ("lzh-brain-rw", "lzh-brain-full"):
        profile_dir = home / "profiles" / name
        profile_dir.mkdir(parents=True)
        (profile_dir / "cordis.patch.yml").write_text("# empty\n", encoding="utf-8")
    monkeypatch.setenv("DSH_HOME", str(home))

    start_gen = dsh_resident.profile_generation()

    def _render_something(profile_name, **kwargs):
        patch = dsh_profile.profile_patch_path(profile_name)
        patch.write_text(patch.read_text(encoding="utf-8") + f"# {profile_name}\n", encoding="utf-8")
        return True, "已同步"

    monkeypatch.setattr(dsh_profile, "ensure_profile_routes", _render_something)
    first = mcp_dsh_sync.sync_mcp_to_dsh()
    assert first["changed"] is True
    assert first["reload"] == "next_turn"
    assert dsh_resident.profile_generation() == start_gen + 1

    # 第二次内容不变 ⇒ 不许再涨代际号（否则每一轮都白白重建内核）
    def _no_change(profile_name, **kwargs):
        return True, "已是最新"

    monkeypatch.setattr(dsh_profile, "ensure_profile_routes", _no_change)
    second = mcp_dsh_sync.sync_mcp_to_dsh()
    assert second["changed"] is False
    assert dsh_resident.profile_generation() == start_gen + 1


def test_resident_kernel_reloads_before_next_turn_after_generation_bump(tmp_path):
    """profile 代际号变了 ⇒ 常驻内核在**开跑前**重建，且不算「崩溃自愈」。"""
    import asyncio
    import os
    import sys
    import textwrap

    script = tmp_path / "fake_resident_p12.py"
    script.write_text(textwrap.dedent(
        """
        import json, os, sys

        def write(obj):
            sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\\n")
            sys.stdout.flush()

        write({"type": "resident_ready", "pid": os.getpid()})
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            req = json.loads(line)
            if req.get("op") == "exit":
                break
            write({"type": "text", "text": "收到"})
            write({"type": "turn_end", "ok": True, "reason": "completed"})
        """
    ), encoding="utf-8")

    from app.core import dsh_resident

    async def scenario():
        kernel = dsh_resident.ResidentKernel(
            key="p12|generation",
            cmd=[sys.executable, str(script)],
            env={"PYTHONIOENCODING": "utf-8"},
            cwd=os.getcwd(),
            label="p12",
        )
        ok, why = await kernel.start()
        assert ok, why
        pid_before = kernel.pid
        events = [e async for e in kernel.ask("第一轮", timeout_s=10)]
        assert events[-1]["type"] == "turn_end"

        dsh_resident.bump_profile_generation()
        events2 = [e async for e in kernel.ask("第二轮", timeout_s=10)]
        assert events2[-1]["type"] == "turn_end"
        pid_after = kernel.pid
        restarts = kernel.restarts
        await kernel.stop()
        return pid_before, pid_after, restarts

    pid_before, pid_after, restarts = asyncio.run(scenario())
    assert pid_before != pid_after, "代际变更后必须换一个读了新 profile 的进程"
    assert restarts == 0, "配置重载不该被记成崩溃自愈"


@pytest.mark.asyncio
async def test_auto_reconnect_reuses_the_single_handshake_path(monkeypatch):
    """重连必须走 connect()（先起接收循环再握手），不许自己重写一遍。"""
    from app.core.mcp_manager import MCPServerConfig, MCPSession, SessionState, TransportType

    cfg = MCPServerConfig(
        name="p12-reconnect",
        transport_type=TransportType.STDIO,
        reconnect_base_delay=0.0,
        reconnect_max_delay=0.0,
    )
    session = MCPSession(cfg, transport=object())
    calls: list[str] = []

    async def fake_disconnect():
        calls.append("disconnect")

    async def fake_connect():
        calls.append("connect")
        session._state = SessionState.CONNECTED

    async def empty_list(*args, **kwargs):
        return []

    monkeypatch.setattr(session, "disconnect", fake_disconnect)
    monkeypatch.setattr(session, "connect", fake_connect)
    monkeypatch.setattr(session, "list_tools", empty_list)
    monkeypatch.setattr(session, "list_resources", empty_list)
    monkeypatch.setattr(session, "list_resource_templates", empty_list)
    monkeypatch.setattr(session, "list_prompts", empty_list)

    await session._auto_reconnect()
    assert calls == ["disconnect", "connect"]
    assert session.state == SessionState.CONNECTED


@pytest.mark.asyncio
async def test_presets_endpoint_returns_runtime_python():
    """界面「一键填入」拿到的命令必须是当前后端解释器，不是 PATH 里的另一个 python。"""
    import sys

    from app.api.mcp import list_mcp_presets

    result = await list_mcp_presets()
    presets = result["data"]["presets"]
    sqlite_preset = next(p for p in presets if p["id"] == "sqlite_story_db")
    assert sqlite_preset["available"] is True
    assert sqlite_preset["command"] == sys.executable
    unavailable = next(p for p in presets if p["id"] == "web_research_fetcher")
    assert unavailable["available"] is False
    assert unavailable["command"] == "python"  # 不可用项不改写，看点是不假装可挂载



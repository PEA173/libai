"""插件管理器测试：清单识别 / 安装源归类 / 本地技能插件全生命周期 / OpenAPI 展开。

全程零外部命令（不执行 npm / git），零真实 LLM 调用，DB 与技能目录均指向临时路径。
"""
import json
from pathlib import Path

import aiosqlite
import pytest

from app.services import plugin_manager as pm


@pytest.fixture
def plugin_env(tmp_path, monkeypatch):
    """把 plugin_manager 的 DB 与技能目录都重定向到 tmp_path。"""
    from app.core import database as core_db
    import app.core.skill_curator as skill_curator

    db_path = tmp_path / "app.db"

    async def _fake_standalone_db(name: str = "app"):
        db = await aiosqlite.connect(str(db_path))
        db.row_factory = aiosqlite.Row
        return db

    monkeypatch.setattr(core_db, "get_standalone_db", _fake_standalone_db)
    monkeypatch.setattr(pm, "_TABLE_READY", False)

    skills_dir = tmp_path / "skills"
    skills_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(skill_curator, "SKILLS_DIR", skills_dir)
    return {"tmp": tmp_path, "skills": skills_dir}


def _write_skill_plugin(root):
    d = root / "my-skill-plugin"
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text("# 我的技能\n\n用于测试的技能正文。", encoding="utf-8")
    (d / "plugin.json").write_text(
        json.dumps({"name": "my-skill-plugin", "version": "1.0.0", "description": "测试技能插件"}, ensure_ascii=False),
        encoding="utf-8",
    )
    return d


# --------------------------------------------------------------------------
# 纯函数
# --------------------------------------------------------------------------

def test_slugify_归一化非法字符():
    assert pm.slugify("My Plugin!!") == "my-plugin"
    assert pm.slugify("@scope/pkg") == "scope-pkg"
    assert pm.slugify("") .startswith("plugin-")


def test_github_安装目录名_不叠出来源前缀():
    """回归（用户截图 2026-12-11）：github/github-mcp-server 被装成
    `github-github-github-mcp-server`（来源前缀 + owner + 仓库名各带一个 github），
    目录名、登记 id、界面标题全跟着重复。"""
    # 仓库名已以 owner 开头：不再重复 owner
    assert pm._github_dir_name("github", "github-mcp-server") == "github-mcp-server"
    # owner 与仓库名不同：仍按 owner 命名空间化，并保留来源前缀
    assert pm._github_dir_name("acme", "foo") == "github-acme-foo"
    # 空 owner 不许生成 plugin-<时间戳> 那种兜底段
    assert pm._github_dir_name("", "bar") == "github-bar"
    # 大小写 / 非法字符照旧归一化
    assert pm._github_dir_name("Acme Inc", "Acme-Tools") == "github-acme-inc-acme-tools"


def test_run_command_用utf8解码_不吞掉非ASCII报错():
    """回归：text=True 走 locale(GBK) 会让读取线程抛 UnicodeDecodeError 而静默丢输出，
    表现为「命令退出码 128: 」没有原因。必须显式 encoding='utf-8' + errors='replace'。"""
    import sys
    script = (
        "import sys;"
        "sys.stderr.buffer.write('致命错误：仓库不存在（中文路径 G:/梨最好食）\\n'.encode('utf-8'));"
        "sys.stderr.flush();"
        "sys.exit(3)"
    )
    ok, msg = pm._run_command([sys.executable, "-c", script])
    assert ok is False
    assert "退出码 3" in msg
    # 关键：非 ASCII 原因必须被完整带出来，而不是空字符串
    assert "仓库不存在" in msg and "梨最好食" in msg


def test_run_command_无输出时给出可操作提示():
    import sys
    ok, msg = pm._run_command([sys.executable, "-c", "import sys; sys.exit(9)"])
    assert ok is False
    assert "退出码 9" in msg
    assert "没有任何输出" in msg


def test_force_rmtree_能删掉只读文件(tmp_path):
    """回归：git clone 的 .git/objects/** 是只读文件，shutil.rmtree 会静默失败
    → 表现为「卸载成功但目录还在」和「重装时 git 报目标目录非空」。"""
    import os
    import stat as stat_mod

    d = tmp_path / "gh"
    pack = d / ".git" / "objects" / "pack"
    pack.mkdir(parents=True)
    f = pack / "x.pack"
    f.write_text("x", encoding="utf-8")
    os.chmod(f, stat_mod.S_IREAD)  # 只读

    assert pm._force_rmtree(d) is True
    assert not d.exists()

    # 目录本就不存在时也应视为成功（幂等）
    assert pm._force_rmtree(d) is True


async def test_github安装_目录按来源命名空间化且非空目录不致命(tmp_path, monkeypatch):
    """回归：npm 与 GitHub 同名会共用 data/plugins/<name>/ 导致互相 rmtree；
    git 又拒绝向非空目录克隆（退出码 128）。现在必须命名空间化 + 冲突时换唯一目录。"""
    monkeypatch.setattr(pm, "PLUGIN_DIR", tmp_path / "plugins")
    (tmp_path / "plugins").mkdir(parents=True, exist_ok=True)

    calls = []

    def _fake_run(cmd, cwd=None, env_extra=None):
        calls.append((cmd, env_extra))
        # 模拟真实 clone：把目标目录建出来，这样第二次调用才会命中「目录已存在」分支
        Path(cmd[-1]).mkdir(parents=True, exist_ok=True)
        return True, ""

    monkeypatch.setattr(pm, "_run_command", _fake_run)

    path, err = await pm._materialize("https://github.com/HanaAyane/dsh-reasoning-effort.git", pm.SOURCE_GITHUB)
    assert err == ""
    assert path is not None
    assert path.name == "github-hanaayane-dsh-reasoning-effort"

    # git 禁止交互式凭据弹窗 + 走 UTF-8 的输出解析由 _run_command 保障
    env = calls[0][1] or {}
    assert env.get("GIT_TERMINAL_PROMPT") == "0"

    # 模拟「目录删不干净」：rmtree 无效且目标仍存在 → 必须换唯一目录而不是报退出码 128
    monkeypatch.setattr(pm.shutil, "rmtree", lambda *a, **k: None)
    path2, err2 = await pm._materialize("https://github.com/HanaAyane/dsh-reasoning-effort.git", pm.SOURCE_GITHUB)
    assert err2 == ""
    assert path2 is not None and path2 != path
    assert path2.name.startswith("github-hanaayane-dsh-reasoning-effort-")


def test_classify_source_识别四类安装源(tmp_path):
    assert pm.classify_source("dsh-plugin-foo") == pm.SOURCE_NPM
    assert pm.classify_source("@scope/pkg") == pm.SOURCE_NPM
    assert pm.classify_source("npm:foo") == pm.SOURCE_NPM
    assert pm.classify_source("owner/repo") == pm.SOURCE_GITHUB
    assert pm.classify_source("https://github.com/a/b.git") == pm.SOURCE_GITHUB
    assert pm.classify_source("https://example.com/plugin.json") == pm.SOURCE_REMOTE

    local = tmp_path / "local-plug"
    local.mkdir()
    assert pm.classify_source(str(local)) == pm.SOURCE_LOCAL


def test_detect_manifest_识别_mcp_插件(tmp_path):
    d = tmp_path / "mcp-plug"
    d.mkdir()
    (d / "dsh-plugin.json").write_text(
        json.dumps({
            "name": "mcp-demo",
            "version": "0.2.0",
            "mcp": {"command": "npx", "args": ["-y", "demo-mcp"], "env": {"TOKEN": "x"}},
        }),
        encoding="utf-8",
    )
    manifest = pm.detect_manifest(d)
    assert manifest.kind == pm.KIND_MCP
    assert manifest.mcp["command"] == "npx"
    assert manifest.mcp["args"] == ["-y", "demo-mcp"]
    assert manifest.version == "0.2.0"


def test_detect_manifest_兼容_mcpServers_写法(tmp_path):
    d = tmp_path / "claude-style"
    d.mkdir()
    (d / "plugin.json").write_text(
        json.dumps({"name": "claude-style", "mcpServers": {"demo": {"url": "https://mcp.example.com/sse"}}}),
        encoding="utf-8",
    )
    manifest = pm.detect_manifest(d)
    assert manifest.kind == pm.KIND_MCP
    assert manifest.mcp["url"] == "https://mcp.example.com/sse"


def test_detect_manifest_识别_skill_与_tools(tmp_path):
    skill_dir = _write_skill_plugin(tmp_path)
    assert pm.detect_manifest(skill_dir).kind == pm.KIND_SKILL

    tools_dir = tmp_path / "tools-plug"
    tools_dir.mkdir()
    (tools_dir / "plugin.json").write_text(
        json.dumps({
            "name": "tools-plug",
            "tools": [{"name": "do_thing", "description": "做事", "parameters": {"type": "object", "properties": {}}}],
        }),
        encoding="utf-8",
    )
    assert pm.detect_manifest(tools_dir).kind == pm.KIND_TOOLS


def test_识别宿主原生插件并给出具体原因(tmp_path):
    """回归：用户让全局 AI 装「MCP」，结果装进来一个 DSH 宿主插件（dsh-reasoning-effort）。
    必须能识别出它是宿主原生插件、记下具体依据，而不是笼统地说「未声明能力」。"""
    d = tmp_path / "dsh-host-plugin"
    d.mkdir()
    (d / "package.json").write_text(json.dumps({
        "name": "dsh-reasoning-effort",
        "version": "0.9.0",
        "description": "Native DeepSeek Harness model selector integration",
        "main": "lib/index.js",
        "dsh": {"client": "./lib/client"},
        "peerDependencies": {
            "@deepseek-ai/cordis": "^4.0.5",
            "@deepseek-ai/dsh-client-ui-model-selection": "^0.2.1",
            "react": "^18.2.0",
        },
        "keywords": ["dsh-plugin"],
    }), encoding="utf-8")
    (d / "cordis.patch.yml").write_text("patch: true\n", encoding="utf-8")

    manifest = pm.detect_manifest(d)
    assert manifest.kind == pm.KIND_PACKAGE
    assert manifest.host_native is True
    reasons = manifest.host_native_reasons
    assert any("dsh" in r for r in reasons)
    assert any("cordis.patch.yml" in r for r in reasons)
    assert any("@deepseek-ai/" in r for r in reasons)
    # 原因要能穿过 to_dict / from_dict（落库再读出来不能丢）
    assert pm.PluginManifest.from_dict(manifest.to_dict()).host_native_reasons == reasons


def test_普通包不会被误判为宿主原生(tmp_path):
    d = tmp_path / "plain-lib"
    d.mkdir()
    (d / "package.json").write_text(json.dumps({
        "name": "plain-lib", "version": "1.0.0", "dependencies": {"lodash": "^4.0.0"},
    }), encoding="utf-8")
    manifest = pm.detect_manifest(d)
    assert manifest.host_native is False
    assert manifest.host_native_reasons == []


def test_宿主原生插件也能被_MCP_声明救回来(tmp_path):
    """只要包里有真正的 MCP 声明，就不算「只能登记」——不能被宿主特征一票否决。"""
    d = tmp_path / "dsh-with-mcp"
    d.mkdir()
    (d / "package.json").write_text(json.dumps({
        "name": "dsh-with-mcp", "version": "1.0.0",
        "peerDependencies": {"@deepseek-ai/cordis": "^4.0.5"},
        "mcp": {"command": "npx", "args": ["-y", "real-mcp"]},
    }), encoding="utf-8")
    manifest = pm.detect_manifest(d)
    assert manifest.kind == pm.KIND_MCP
    assert manifest.host_native is False


def test_expand_openapi_展开为_http_工具(tmp_path):
    d = tmp_path / "openapi-plug"
    d.mkdir()
    (d / "openapi.json").write_text(json.dumps({
        "openapi": "3.0.0",
        "servers": [{"url": "https://api.example.com"}],
        "paths": {
            "/items": {
                "get": {
                    "operationId": "listItems",
                    "summary": "列出条目",
                    "parameters": [{"name": "q", "in": "query", "required": True, "schema": {"type": "string"}}],
                }
            }
        },
    }), encoding="utf-8")

    manifest = pm.detect_manifest(d)
    assert manifest.kind == pm.KIND_OPENAPI

    rec = pm.PluginRecord(
        id="openapi-plug", name="openapi-plug", display_name="openapi-plug",
        version="", description="", kind=pm.KIND_OPENAPI, source_type=pm.SOURCE_LOCAL,
        source_ref=str(d), install_path=str(d), manifest=manifest.to_dict(),
    )
    tools = pm._expand_openapi(rec)
    assert len(tools) == 1
    assert tools[0]["name"] == "listItems"
    assert tools[0]["url"] == "https://api.example.com/items"
    assert tools[0]["parameters"]["required"] == ["q"]


# --------------------------------------------------------------------------
# 生命周期（临时 DB + 临时技能目录）
# --------------------------------------------------------------------------

async def test_本地技能插件_安装启用停用卸载全链路(plugin_env):
    src = _write_skill_plugin(plugin_env["tmp"])
    skills_dir = plugin_env["skills"]

    result = await pm.install_plugin(str(src), source_type="local", enable=True)
    assert result["success"] is True
    pid = result["manifest"]["id"]
    assert pid == "my-skill-plugin"

    activation = result["activation"]
    assert activation["success"] is True, activation.get("error")
    assert activation["plugin"]["enabled"] is True
    assert activation["plugin"]["status"] == "active"
    assert (skills_dir / f"{pid}.md").is_file()

    # 列表与统计
    items = await pm.list_plugins()
    assert [i.id for i in items] == [pid]
    stats = await pm.plugin_stats()
    assert stats["total"] == 1 and stats["enabled"] == 1

    # 停用后技能文件被回收
    disabled = await pm.disable_plugin(pid)
    assert disabled["success"] is True
    assert disabled["plugin"]["enabled"] is False
    assert not (skills_dir / f"{pid}.md").exists()

    # 重新启用 → 卸载
    assert (await pm.enable_plugin(pid))["success"] is True
    assert (skills_dir / f"{pid}.md").is_file()
    uninstalled = await pm.uninstall_plugin(pid)
    assert uninstalled["success"] is True
    assert await pm.get_plugin(pid) is None
    assert not (skills_dir / f"{pid}.md").exists()


async def test_无能力插件标为仅登记而非失败(plugin_env):
    """原生宿主插件（只有 package.json）不能在本软件执行：如实标 registered，不算错误。"""
    d = plugin_env["tmp"] / "plain-pkg"
    d.mkdir()
    (d / "package.json").write_text(json.dumps({"name": "plain-pkg", "version": "1.0.0"}), encoding="utf-8")

    result = await pm.install_plugin(str(d), source_type="local", enable=True)
    assert result["success"] is True
    activation = result["activation"]
    assert activation["success"] is False
    assert activation["reason"] == "no_capability"
    assert "已登记" in activation["error"]
    rec = activation["plugin"]
    assert rec["enabled"] is False
    assert rec["status"] == "registered"
    # 「仅登记」不是错误：不写 last_error（避免 UI 把它当故障展示）
    stored = await pm.get_plugin("plain-pkg")
    assert stored is not None and stored.last_error == ""


async def test_安装不存在的本地路径返回结构化失败(plugin_env):
    result = await pm.install_plugin(str(plugin_env["tmp"] / "nope"), source_type="local")
    assert result["success"] is False
    assert "不存在" in result["error"]


async def test_mcp插件激活_注册服务器与工具并提升为WRITE(plugin_env, monkeypatch):
    """MCP 适配器接线：add_server → 落盘 → connect → 代理工具进总线 → 提升 WRITE。

    用假 MCP 管理器/代理替身，不启动真实 MCP 服务器，也不污染全局工具总线。
    """
    from app.core import mcp_manager as mm
    from app.core import mcp_storage as ms
    from app.core import mcp_tools as mt
    from app.core.agent_tool_registry import AgentToolRegistry

    class _FakeManager:
        def __init__(self):
            self.added = []
            self.connected = []
            self.removed = []

        async def add_server(self, cfg):
            self.added.append(cfg)
            return True

        async def connect(self, name):
            self.connected.append(name)
            return True

        async def remove_server(self, name):
            self.removed.append(name)
            return True

    class _FakeProxy:
        def __init__(self):
            self.registered = []
            self.unregistered = []

        async def register_server_tools(self, name):
            AgentToolRegistry.register_tool(
                name=f"mcp_{name}_hello",
                description="假 MCP 工具",
                func=lambda **kwargs: {"ok": True},
                schema={"type": "object", "properties": {}},
                category="mcp",
                server_name=name,
            )
            self.registered.append(name)
            return 1

        async def unregister_server_tools(self, name):
            AgentToolRegistry.unregister_tool(f"mcp_{name}_hello")
            self.unregistered.append(name)
            return 1

    manager, proxy = _FakeManager(), _FakeProxy()
    saved, deleted = [], []
    monkeypatch.setattr(mm, "get_mcp_manager", lambda: manager)
    monkeypatch.setattr(ms, "save_single_server_config", lambda cfg: saved.append(cfg) or True)
    monkeypatch.setattr(ms, "delete_single_server_config", lambda name: deleted.append(name) or True)
    monkeypatch.setattr(mt, "_get_proxy", lambda: proxy)

    d = plugin_env["tmp"] / "mcp-plug"
    d.mkdir()
    (d / "dsh-plugin.json").write_text(json.dumps({
        "name": "mcp-plug",
        "mcp": {"command": "npx", "args": ["-y", "demo-mcp"], "env": {"TOKEN": "t"}},
    }), encoding="utf-8")

    result = await pm.install_plugin(str(d), source_type="local", enable=True)
    pid = result["manifest"]["id"]
    activation = result["activation"]
    assert activation["success"] is True, activation.get("error")
    assert activation["plugin"]["status"] == "active"

    server_name = f"plugin:{pid}"
    assert len(manager.added) == 1
    cfg = manager.added[0]
    assert cfg.name == server_name
    assert cfg.command == "npx"
    assert cfg.args == ["-y", "demo-mcp"]
    assert cfg.env["TOKEN"] == "t"
    assert cfg.transport_type.value == "stdio"
    assert [c.name for c in saved] == [server_name]
    assert manager.connected == [server_name]
    assert proxy.registered == [server_name]

    # 关键安全断言：插件引入的 MCP 工具必须走确认门（WRITE），不得默认 READ 静默执行
    tool_name = f"mcp_{server_name}_hello"
    meta = AgentToolRegistry.get_tool_metadata(tool_name)
    assert meta is not None, "MCP 工具未进入工具总线"
    assert meta.get("permission_level") == "WRITE"

    # 停用：注销总线工具 + 移除服务器 + 删除落盘配置
    disabled = await pm.disable_plugin(pid)
    assert disabled["success"] is True
    assert proxy.unregistered == [server_name]
    assert manager.removed == [server_name]
    assert deleted == [server_name]
    assert AgentToolRegistry.get_tool_metadata(tool_name) is None


async def test_mcp插件_缺command与url时激活失败并落错误原因(plugin_env):
    """声明了 mcp 但没有 command/url：必须报错，不能静默成功。"""
    d = plugin_env["tmp"] / "bad-mcp"
    d.mkdir()
    (d / "dsh-plugin.json").write_text(
        json.dumps({"name": "bad-mcp", "mcp": {"foo": "bar"}}), encoding="utf-8",
    )
    result = await pm.install_plugin(str(d), source_type="local", enable=True)
    activation = result["activation"]
    assert activation["success"] is False
    assert activation["reason"] == "activation_error"
    assert "command" in activation["error"] or "url" in activation["error"]
    assert activation["plugin"]["status"] == "error"


# --------------------------------------------------------------------------
# 插件脚手架（「让 Agent 创建插件」）
# --------------------------------------------------------------------------

def test_脚手架_技能形态生成标准_SKILL_md(tmp_path, monkeypatch):
    monkeypatch.setattr(pm, "PLUGIN_DIR", tmp_path / "plugins")
    result = pm.scaffold_plugin(
        name="我的节奏顾问", kind="skill",
        description="检查章节节奏", when_to_use="检查节奏，评估钩子",
    )
    assert result["success"] is True, result.get("error")
    root = Path(result["path"])
    assert root.is_dir()
    assert set(result["files"]) == {"plugin.json", "SKILL.md", "README.md"}

    skill_md = (root / "SKILL.md").read_text(encoding="utf-8")
    assert skill_md.startswith("---\n")
    assert "name:" in skill_md and "keywords:" in skill_md
    assert "## Prompt" in skill_md

    manifest = json.loads((root / "plugin.json").read_text(encoding="utf-8"))
    assert manifest["kind"] == "skill"
    # 生成后能被 detect_manifest 正确识别
    assert result["kind"] == pm.KIND_SKILL


def test_脚手架_四形态各自产物与同名保护(tmp_path, monkeypatch):
    monkeypatch.setattr(pm, "PLUGIN_DIR", tmp_path / "plugins")

    mcp = pm.scaffold_plugin(name="mcp-demo", kind="mcp")
    assert mcp["success"] and mcp["kind"] == pm.KIND_MCP

    tools = pm.scaffold_plugin(name="tools-demo", kind="tools")
    assert tools["success"] and tools["kind"] == pm.KIND_TOOLS

    openapi = pm.scaffold_plugin(name="api-demo", kind="openapi")
    assert openapi["success"] and openapi["kind"] == pm.KIND_OPENAPI
    assert "openapi.json" in openapi["files"]

    # 同名目录已存在 → 拒绝（除非 overwrite）
    again = pm.scaffold_plugin(name="mcp-demo", kind="mcp")
    assert again["success"] is False and "已存在" in again["error"]
    assert pm.scaffold_plugin(name="mcp-demo", kind="mcp", overwrite=True)["success"] is True

    # 非法形态 / 空名字
    assert pm.scaffold_plugin(name="x", kind="nope")["success"] is False
    assert pm.scaffold_plugin(name="   ")["success"] is False


async def test_脚手架创建后立即可用_技能注册进技能目录(plugin_env, monkeypatch):
    """create_and_install_plugin：造出来的 skill 插件必须真的进技能目录并可停用回收。"""
    monkeypatch.setattr(pm, "PLUGIN_DIR", plugin_env["tmp"] / "plugins")
    skills_dir = plugin_env["skills"]

    result = await pm.create_and_install_plugin(
        name="节奏顾问", kind="skill", description="检查章节节奏", when_to_use="检查节奏",
    )
    assert result["success"] is True, result.get("error")
    install = result["installation"]
    assert install["success"] is True
    pid = install["manifest"]["id"]

    assert (skills_dir / f"{pid}.md").is_file()
    stored = await pm.get_plugin(pid)
    assert stored is not None and stored.enabled is True and stored.status == "active"
    # 本地目录安装源：install_path 指向脚手架目录
    assert stored.source_type == pm.SOURCE_LOCAL
    assert stored.install_path == result["path"]

    # 卸载后技能文件回收，但脚手架目录保留（本地目录不删用户文件）
    await pm.uninstall_plugin(pid)
    assert not (skills_dir / f"{pid}.md").exists()
    assert Path(result["path"]).exists()


# --------------------------------------------------------------------------
# 安装详情（用户要求「增加安装插件的详情」，对标 DSH 的安装对话框）
# --------------------------------------------------------------------------

async def test_安装成功时返回可展示的安装详情步骤(plugin_env):
    src = _write_skill_plugin(plugin_env["tmp"])
    result = await pm.install_plugin(str(src), source_type="local", enable=True)

    assert result["success"] is True
    steps = result["steps"]
    assert isinstance(steps, list) and steps

    kinds = [s["step"] for s in steps]
    # 至少要能说清：从哪来 → 识别成什么 → 登记到哪 → 启用结果
    assert "local" in kinds
    assert "detect" in kinds
    assert "register" in kinds
    assert "activate" in kinds

    for s in steps:
        assert set(s) >= {"step", "label", "command", "ok", "output", "target"}
        assert isinstance(s["label"], str) and s["label"]
        assert s["ok"] is True

    # 安装位置必须能显示给用户
    assert any(s["target"] == str(src) for s in steps)
    # 识别步骤要写明形态
    detect = next(s for s in steps if s["step"] == "detect")
    assert pm.KIND_SKILL in detect["output"]


async def test_安装失败也返回详情且标出失败步骤(plugin_env):
    result = await pm.install_plugin(str(plugin_env["tmp"] / "not-here"), source_type="local")
    assert result["success"] is False
    steps = result["steps"]
    assert steps and steps[-1]["ok"] is False
    assert steps[-1]["step"] == "local"


def test_安装详情会隐藏凭据():
    """安装日志常常带 registry / 仓库 URL，绝不能把 token 渲染到界面上。"""
    steps = []
    pm._record_step(
        steps, "npm-install", "npm 安装依赖",
        command="npm install --registry https://user:secret-token@registry.example.com pkg",
        output="auth https://user:secret-token@registry.example.com used",
    )
    text = json.dumps(steps, ensure_ascii=False)
    assert "secret-token" not in text
    assert "已隐藏凭据" in text


# --------------------------------------------------------------------------
# 卸载处置（P1-5）：微插件已安装副本要清，工作台源码与用户本地目录绝不删
# --------------------------------------------------------------------------

def _write_micro_copy(root, slug="pomodoro"):
    """按 install_micro_plugin_to_libai 的落盘形状造一份已安装副本。"""
    d = root / slug
    d.mkdir(parents=True, exist_ok=True)
    (d / "index.html").write_text("<html><body>番茄钟</body></html>", encoding="utf-8")
    (d / "plugin.json").write_text(
        json.dumps({
            "id": slug, "name": slug, "displayName": "番茄钟", "version": "1.0.0",
            "kind": "package", "entry": "index.html", "slots": ["nav_page"],
            "permissions": ["storage"], "micro_workbench_slug": slug,
        }, ensure_ascii=False),
        encoding="utf-8",
    )
    return d


async def test_卸载微插件_清已安装副本但保留工作台源码(plugin_env, monkeypatch):
    tmp = plugin_env["tmp"]
    monkeypatch.setattr(pm, "PLUGIN_DIR", tmp / "plugins")
    copy_dir = _write_micro_copy(tmp / "plugins")
    # 工作台源码目录（用户自建/官方模板源）与副本同名，卸载绝不能碰
    source_dir = tmp / "micro_plugins" / "pomodoro"
    source_dir.mkdir(parents=True)
    (source_dir / "index.html").write_text("<html>源码</html>", encoding="utf-8")
    (source_dir / "manifest.json").write_text(
        json.dumps({"id": "pomodoro", "name": "番茄钟"}, ensure_ascii=False), encoding="utf-8",
    )

    result = await pm.install_plugin(str(copy_dir), source_type="local", enable=False)
    assert result["success"] is True, result.get("error")
    pid = result["manifest"]["id"]

    uninstalled = await pm.uninstall_plugin(pid)
    assert uninstalled["success"] is True
    assert uninstalled["removed_installed_copy"] is True
    assert not copy_dir.exists(), "已安装副本应被清理，卸载后不能留可运行残留"
    assert (source_dir / "index.html").is_file(), "工作台源码必须保留，重装靠它"
    assert await pm.get_plugin(pid) is None


async def test_卸载本地目录插件_不删用户目录(plugin_env, monkeypatch):
    """用户自己的本地目录即使清单带 micro 标记，也不是已安装副本，不删。"""
    tmp = plugin_env["tmp"]
    monkeypatch.setattr(pm, "PLUGIN_DIR", tmp / "plugins")
    user_dir = _write_micro_copy(tmp / "my-own", slug="my-tool")

    result = await pm.install_plugin(str(user_dir), source_type="local", enable=False)
    assert result["success"] is True, result.get("error")

    uninstalled = await pm.uninstall_plugin(result["manifest"]["id"])
    assert uninstalled["success"] is True
    assert uninstalled["removed_installed_copy"] is False
    assert (user_dir / "index.html").is_file()


async def test_卸载微插件_副本标记对不上时保守不删(plugin_env, monkeypatch):
    """plugins/<slug> 里 plugin.json 自称的 slug 与登记对不上：认不出就不删。"""
    tmp = plugin_env["tmp"]
    monkeypatch.setattr(pm, "PLUGIN_DIR", tmp / "plugins")
    copy_dir = _write_micro_copy(tmp / "plugins")
    result = await pm.install_plugin(str(copy_dir), source_type="local", enable=False)
    assert result["success"] is True, result.get("error")

    # 安装后目录被换/改过：清单不再自称同一 slug
    raw = json.loads((copy_dir / "plugin.json").read_text(encoding="utf-8"))
    raw["micro_workbench_slug"] = "someone-else"
    (copy_dir / "plugin.json").write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")

    uninstalled = await pm.uninstall_plugin(result["manifest"]["id"])
    assert uninstalled["success"] is True
    assert uninstalled["removed_installed_copy"] is False
    assert (copy_dir / "index.html").is_file()


async def test_卸载微插件_remove_files为假时保留副本(plugin_env, monkeypatch):
    tmp = plugin_env["tmp"]
    monkeypatch.setattr(pm, "PLUGIN_DIR", tmp / "plugins")
    copy_dir = _write_micro_copy(tmp / "plugins")
    result = await pm.install_plugin(str(copy_dir), source_type="local", enable=False)
    assert result["success"] is True, result.get("error")

    uninstalled = await pm.uninstall_plugin(result["manifest"]["id"], remove_files=False)
    assert uninstalled["success"] is True
    assert uninstalled["removed_installed_copy"] is False
    assert (copy_dir / "index.html").is_file()

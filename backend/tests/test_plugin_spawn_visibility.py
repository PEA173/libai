"""T-079 — 「装插件 = 授权一条命令在本机起进程」必须看得见，且受限策略下不撒谎。

覆盖点：
  1. spawn_commands 提取：有 mcp.command 的插件 → 1 条且 args 原样保留；纯 UI 插件 → 空数组；
     只声明 url 的远程服务器 → 空数组（不起进程就不构成授权项）；多服务清单 → 全部列出。
  2. 列表 / 详情 / 安装预览 / 启用 的返回形态都带 spawn_commands 与 spawn_policy。
  3. 受限策略下启用带命令的插件 → 明确失败（reason=spawn_denied）+ 409，且
     asyncio.create_subprocess_exec 从未被调用、mcp_servers.json 不落盘、记录仍是未启用。
  4. 默认（全权）策略行为不变：插件照常启用，命令行照常被尝试执行。

零外部命令、零真实进程：spawn 一律被替身接管。
"""
import asyncio
import json
from pathlib import Path

import aiosqlite
import pytest

from app.services import plugin_manager as pm

READ_ONLY = "read-only"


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


@pytest.fixture
def mcp_cfg_file(tmp_path, monkeypatch):
    cfg = tmp_path / "mcp_servers.json"
    monkeypatch.setattr("app.core.mcp_storage.get_mcp_config_path", lambda: cfg)
    return cfg


@pytest.fixture
def forbid_spawn(monkeypatch):
    """一被调用就失败的 spawn 替身：调用记录为空 = 进程真的没起。"""
    calls = []

    async def _fake_spawn(*args, **kwargs):
        calls.append(args)
        raise AssertionError(f"受限策略下不应启动进程，却收到了 spawn 调用: {args!r}")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _fake_spawn)
    return calls


def _write_plugin(root: Path, name: str, manifest: dict) -> Path:
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "plugin.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    return d


def _mcp_plugin_dir(root: Path) -> Path:
    return _write_plugin(root, "demo-mcp-plugin", {
        "name": "demo-mcp-plugin",
        "version": "1.0.0",
        "description": "带一条本地命令的 MCP 插件",
        "mcp": {"command": "python", "args": ["-m", "demo_srv", "--port", "0"]},
    })


def _record(manifest: pm.PluginManifest, path: Path) -> pm.PluginRecord:
    return pm.PluginRecord(
        id=manifest.id,
        name=manifest.name,
        display_name=manifest.display_name or manifest.name,
        version=manifest.version,
        description=manifest.description,
        kind=manifest.kind,
        source_type=pm.SOURCE_LOCAL,
        source_ref=str(path),
        install_path=str(path),
        manifest=manifest.to_dict(),
        enabled=False,
        experimental=False,
        status="installed",
        last_error="",
        capabilities=[],
    )


# --------------------------------------------------------------------------
# 1. spawn_commands 提取
# --------------------------------------------------------------------------

def test_有mcp_command的插件提取出一条命令且args原样保留(tmp_path):
    path = _mcp_plugin_dir(tmp_path)
    manifest = pm.detect_manifest(path)

    expected = [{"command": "python", "args": ["-m", "demo_srv", "--port", "0"]}]
    assert manifest.spawn_commands == expected
    assert manifest.to_dict()["spawn_commands"] == expected
    # 记录层（落库后再次读出）同样带着它，界面列表才有东西可展示
    assert _record(manifest, path).to_dict()["spawn_commands"] == expected
    assert pm.format_spawn_command(expected[0]) == "python -m demo_srv --port 0"


def test_纯ui插件没有命令(tmp_path):
    path = _write_plugin(tmp_path, "pure-ui", {"name": "pure-ui", "displayName": "纯界面插件"})
    manifest = pm.detect_manifest(path)

    assert manifest.spawn_commands == []
    assert _record(manifest, path).to_dict()["spawn_commands"] == []


def test_只有url的远程服务器不算起进程(tmp_path):
    path = _write_plugin(tmp_path, "remote-mcp", {
        "name": "remote-mcp",
        "mcp": {"url": "https://example.com/sse", "transport_type": "sse"},
    })
    manifest = pm.detect_manifest(path)

    assert manifest.kind == pm.KIND_MCP   # 仍然是 MCP 插件
    assert manifest.spawn_commands == []  # 但不起进程 → 不构成授权项


def test_多服务清单把每条命令都列出来(tmp_path):
    path = _write_plugin(tmp_path, "multi-mcp", {
        "name": "multi-mcp",
        "mcpServers": {
            "alpha": {"command": "alpha-bin"},
            "beta": {"command": "beta-bin", "args": ["--x", "--y"]},
            "gamma": {"url": "http://127.0.0.1:9/sse"},
        },
    })
    manifest = pm.detect_manifest(path)

    assert manifest.spawn_commands == [
        {"command": "alpha-bin", "args": []},
        {"command": "beta-bin", "args": ["--x", "--y"]},
    ]


def test_老记录没有spawn_commands键时退回mcp声明():
    legacy = {"mcp": {"command": "node", "args": ["srv.js"]}}
    assert pm.spawn_commands_from_manifest(legacy) == [{"command": "node", "args": ["srv.js"]}]
    assert pm.spawn_commands_from_manifest({"mcp": {"url": "https://x/sse"}}) == []
    assert pm.spawn_commands_from_manifest({}) == []


def test_命令行里的凭据被隐藏():
    cmds = pm.spawn_commands_from_manifest(
        {"mcp": {"command": "npx", "args": ["--registry=https://user:tok@npm.example.com/", "pkg"]}}
    )
    assert "tok" not in json.dumps(cmds, ensure_ascii=False)


# --------------------------------------------------------------------------
# 2. 接口形态：spawn_commands + spawn_policy
# --------------------------------------------------------------------------

async def test_列表与详情接口带命令与策略(plugin_env, monkeypatch, mcp_cfg_file):
    monkeypatch.setenv("TERMINAL_CONFINE_POLICY", READ_ONLY)
    from app.api import plugins as plugins_api

    path = _mcp_plugin_dir(plugin_env["tmp"])
    rec = _record(pm.detect_manifest(path), path)
    await pm._upsert(rec)

    listed = await plugins_api.list_plugins_api()
    assert listed["data"]["spawn_policy"] == {"policy": READ_ONLY, "allowed": False}
    row = next(p for p in listed["data"]["installed"] if p["id"] == rec.id)
    assert row["spawn_commands"] == [{"command": "python", "args": ["-m", "demo_srv", "--port", "0"]}]
    assert row["spawn_blocked"] is True

    detail = await plugins_api.get_plugin_api(rec.id)
    assert detail["data"]["spawn_policy"]["allowed"] is False
    assert detail["data"]["plugin"]["spawn_commands"] == row["spawn_commands"]


async def test_安装前预览接口就能看到命令(plugin_env, monkeypatch, mcp_cfg_file):
    monkeypatch.delenv("TERMINAL_CONFINE_POLICY", raising=False)
    from app.api import plugins as plugins_api

    path = _mcp_plugin_dir(plugin_env["tmp"])
    preview = await plugins_api.detect_plugin_api(plugins_api.DetectPluginRequest(path=str(path)))

    assert preview["data"]["manifest"]["spawn_commands"] == [
        {"command": "python", "args": ["-m", "demo_srv", "--port", "0"]},
    ]
    assert preview["data"]["spawn_policy"]["allowed"] is True


# --------------------------------------------------------------------------
# 3. 受限策略：明确失败 + 进程真的没起
# --------------------------------------------------------------------------

async def test_受限策略下启用带命令插件明确失败且不起进程(
    plugin_env, monkeypatch, forbid_spawn, mcp_cfg_file,
):
    monkeypatch.setenv("TERMINAL_CONFINE_POLICY", READ_ONLY)
    path = _mcp_plugin_dir(plugin_env["tmp"])
    rec = _record(pm.detect_manifest(path), path)
    await pm._upsert(rec)

    result = await pm.enable_plugin(rec.id)

    # 明确失败，而不是「已启用但服务静默起不来」
    assert result["success"] is False
    assert result["reason"] == "spawn_denied"
    assert "当前权限档不允许" in result["error"]
    assert result["spawn_commands"] == [{"command": "python", "args": ["-m", "demo_srv", "--port", "0"]}]
    assert result["spawn_policy"] == {"policy": READ_ONLY, "allowed": False}

    # 进程真的没起，配置也没落盘（否则开机自启会留个永远起不来的孤儿）
    assert forbid_spawn == []
    assert not mcp_cfg_file.exists()

    stored = await pm.get_plugin(rec.id)
    assert stored is not None and stored.enabled is False
    assert stored.to_dict()["spawn_blocked"] is True


async def test_接口层受限策略返回409与可读原因(
    plugin_env, monkeypatch, forbid_spawn, mcp_cfg_file,
):
    monkeypatch.setenv("TERMINAL_CONFINE_POLICY", READ_ONLY)
    from app.api import plugins as plugins_api

    path = _mcp_plugin_dir(plugin_env["tmp"])
    rec = _record(pm.detect_manifest(path), path)
    await pm._upsert(rec)

    response = await plugins_api.enable_plugin_api(rec.id)
    assert response.status_code == 409

    body = json.loads(response.body.decode("utf-8"))
    assert body["code"] == 409
    assert body["reason"] == "spawn_denied"
    assert "需要在本机运行命令" in body["message"]
    assert body["data"]["spawn_policy"]["allowed"] is False
    assert forbid_spawn == []


# --------------------------------------------------------------------------
# 4. 默认（全权）策略：行为与改动前一致
# --------------------------------------------------------------------------

async def test_全权策略下照常启用并真的尝试起进程(
    plugin_env, monkeypatch, mcp_cfg_file,
):
    monkeypatch.delenv("TERMINAL_CONFINE_POLICY", raising=False)
    calls = []

    async def _fake_spawn(*args, **kwargs):
        calls.append(args)
        raise FileNotFoundError  # 连接失败只让 MCP 连不上，不阻断启用（与改动前一致）

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _fake_spawn)

    path = _mcp_plugin_dir(plugin_env["tmp"])
    rec = _record(pm.detect_manifest(path), path)
    await pm._upsert(rec)

    result = await pm.enable_plugin(rec.id)
    try:
        assert result["success"] is True
        assert result["reason"] == ""
        assert result["spawn_policy"]["allowed"] is True
        assert calls, "全权策略下命令行必须被真的交付给 spawn"
        assert any(c.startswith("mcp:") for c in result["plugin"]["capabilities"])
        assert mcp_cfg_file.exists()  # 配置照旧持久化（开机自启行为不变）
        assert result["plugin"]["spawn_blocked"] is False
    finally:
        await pm.disable_plugin(rec.id)

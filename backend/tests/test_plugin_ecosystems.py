"""跨生态插件识别与激活（第 3 项：「插件必须真正可用」）

用户诉求：「必须要支持 deepseek harness、codex（chatgpt）、github 的插件」。
本文件钉住**可移植**那一半——即这些生态里真正能跨宿主运行的东西：
  - MCP 服务（Claude Code / Cursor / DSH / Codex 通用），含 `.mcp.json` 与
    `.claude-plugin/plugin.json` 两种约定位置；
  - Agent Skill：根 `SKILL.md`、`skills/<name>/SKILL.md`、`commands/*.md`（可多个）。
至于「依赖宿主私有运行时的原生 UI 插件」，另见 test_plugin_manager 里的宿主原生用例
（本软件无法执行，只能登记，这是架构硬约束而非实现缺陷）。
"""
import json
from pathlib import Path

import pytest

from app.services import plugin_manager as pm
# plugin_env 夹具定义在同目录的 test_plugin_manager.py 里（非 conftest），
# pytest 允许把夹具导入到本模块命名空间后直接使用。
from tests.test_plugin_manager import plugin_env  # noqa: F401


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


# --------------------------------------------------------------------------
# 识别
# --------------------------------------------------------------------------

def test_识别_claude_生态的_点mcp配置文件(tmp_path):
    """Claude Code 仓库常把 MCP 放在根目录 .mcp.json（{"mcpServers": {...}}）。"""
    d = tmp_path / "cc-mcp-plugin"
    d.mkdir()
    _write(d / ".mcp.json", json.dumps({
        "mcpServers": {"filesystem": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem"]}},
    }))
    manifest = pm.detect_manifest(d)
    assert manifest.kind == pm.KIND_MCP
    assert manifest.mcp.get("command") == "npx"
    # 这种包不该被当成「宿主原生插件」
    assert manifest.host_native is False


def test_识别_claude_plugin_清单里的_mcpServers(tmp_path):
    d = tmp_path / "cc-plugin"
    d.mkdir()
    _write(d / ".claude-plugin" / "plugin.json", json.dumps({
        "name": "cc-plugin",
        "version": "1.2.0",
        "description": "带 MCP 的 Claude 插件",
        "mcpServers": {"search": {"command": "npx", "args": ["-y", "some-mcp"]}},
    }))
    manifest = pm.detect_manifest(d)
    assert manifest.kind == pm.KIND_MCP
    assert manifest.mcp.get("command") == "npx"
    assert manifest.version == "1.2.0"
    assert manifest.description == "带 MCP 的 Claude 插件"


def test_发现技能目录下的多个_SKILL_md(tmp_path):
    """Claude 插件常见形态：skills/<name>/SKILL.md 一个包里带多个技能。"""
    d = tmp_path / "multi-skill"
    d.mkdir()
    _write(d / "skills" / "rhythm" / "SKILL.md", "# 节奏顾问\n检查章节节奏")
    _write(d / "skills" / "naming" / "SKILL.md", "# 取名顾问\n检查角色命名")
    manifest = pm.detect_manifest(d)
    assert manifest.kind == pm.KIND_SKILL
    files = manifest.skill.get("files") or []
    assert len(files) == 2
    assert all(f.endswith("SKILL.md") for f in files)


def test_commands_目录下的斜杠命令也当技能(tmp_path):
    """Claude Code 把 commands/*.md 当作可复用提示词资产，等价于技能。"""
    d = tmp_path / "cmd-plugin"
    d.mkdir()
    _write(d / "commands" / "tighten.md", "把这段文字收紧 20%")
    manifest = pm.detect_manifest(d)
    assert manifest.kind == pm.KIND_SKILL
    assert any(str(f).endswith("tighten.md") for f in (manifest.skill.get("files") or []))


def test_技能扫描跳过_git_与_node_modules(tmp_path):
    d = tmp_path / "noise"
    d.mkdir()
    _write(d / "SKILL.md", "# 真技能")
    _write(d / ".git" / "hooks" / "SKILL.md", "# 假的")
    _write(d / "node_modules" / "dep" / "SKILL.md", "# 依赖里的")
    files = pm.discover_skill_files(d)
    assert len(files) == 1
    assert files[0].name == "SKILL.md"
    assert ".git" not in files[0].parts
    assert "node_modules" not in files[0].parts


def test_MCP_优先于技能(tmp_path):
    """同时声明 mcp 与 SKILL.md 时按 MCP 激活（能力更强），不降级成纯技能。"""
    d = tmp_path / "both"
    d.mkdir()
    _write(d / "SKILL.md", "# 技能")
    _write(d / "plugin.json", json.dumps({
        "name": "both", "mcp": {"command": "npx", "args": ["-y", "x"]},
    }))
    assert pm.detect_manifest(d).kind == pm.KIND_MCP


# --------------------------------------------------------------------------
# 激活 / 停用（真正的「可用」）
# --------------------------------------------------------------------------

async def test_多技能包激活后每个技能都进技能目录_停用后全部回收(plugin_env):
    skills_dir = plugin_env["skills"]
    d = plugin_env["tmp"] / "multi"
    _write(d / "SKILL.md", "# 主技能")
    _write(d / "skills" / "b" / "SKILL.md", "# 第二技能")

    result = await pm.install_plugin(str(d), source_type="local", enable=True)
    assert result["success"] is True, result.get("error")
    pid = result["manifest"]["id"]
    activation = result["activation"]
    assert activation["success"] is True, activation.get("error")

    caps = activation["plugin"]["capabilities"]
    skill_caps = [c for c in caps if c.startswith("skill:")]
    assert len(skill_caps) == 2, caps

    # 两个技能文件都必须真的落到技能目录
    assert (skills_dir / f"{pid}.md").is_file()
    assert (skills_dir / f"{pid}-2.md").is_file()

    # 停用后两个都要回收，不能留孤儿
    disabled = await pm.disable_plugin(pid)
    assert disabled["success"] is True
    assert not (skills_dir / f"{pid}.md").exists()
    assert not (skills_dir / f"{pid}-2.md").exists()


async def test_点mcp插件激活后注册真实_MCP_服务器(plugin_env):
    """把 .mcp.json 形态的插件一路走通到 MCP 注册（这是「真能用」的证据）。"""
    d = plugin_env["tmp"] / "cc"
    _write(d / ".mcp.json", json.dumps({
        "mcpServers": {"demo": {"command": "npx", "args": ["-y", "demo-mcp"]}},
    }))
    result = await pm.install_plugin(str(d), source_type="local", enable=True)
    assert result["success"] is True, result.get("error")
    activation = result["activation"]
    assert activation["success"] is True, activation.get("error")
    caps = activation["plugin"]["capabilities"]
    assert any(c.startswith("mcp:") for c in caps), caps

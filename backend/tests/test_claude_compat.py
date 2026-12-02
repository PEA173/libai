"""Claude 插件执行语义层测试。

B7 之后语义层的**执行世界**（内核事件拦截 / 子代理注册 / 系统提示装配）随旧底座一起删掉，
所以本文件只保留两件事：

1. 纯单元语义（matcher 匹配、exit 2 / permissionDecision 解析）——
   这些是 claude_compat 本体自己的逻辑，与内核无关；
2. 生产侧接线已被摘除的表态证明：plugin_manager 遇到这类插件现在如实跳过 + 一条 warning，
   既不抛异常，也不假装成功。

claude_compat 本体本轮保留（下一步单独收尾），因此不测它的「被调用」路径。
测试用的假插件在 tmp_path 里现造——不依赖任何外部样本，格式对齐
Claude 官方 hooks reference（hooks/hooks.json、matcher、exit 2、
permissionDecision、${CLAUDE_PLUGIN_ROOT}、agents/*.md frontmatter、
output-styles/*.md）。
"""

import json
import sys
import textwrap
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


# ---------------------------------------------------------------------------
# 事件语义单元：matcher / 输出解析
# ---------------------------------------------------------------------------


def test_matcher_semantics_aligns_with_claude():
    from app.services.claude_compat import matcher_matches

    assert matcher_matches("", "anything")
    assert matcher_matches("*", "anything")
    assert matcher_matches("Bash", "Bash")
    assert not matcher_matches("Bash", "Bashish")  # 精确匹配不是子串
    assert matcher_matches("Edit|Write", "Write")
    assert matcher_matches("Edit, Write", "Edit")
    assert matcher_matches("^Notebook", "NotebookEdit")  # 正则 unanchored search
    assert matcher_matches(".*write.*", "note_write_v2")
    assert not matcher_matches("^Edit$", "NotebookEdit")


def test_decision_from_output_exit_semantics():
    from app.services.claude_compat import _decision_from_output

    # exit 2 → 阻断，stderr 是原因
    d = _decision_from_output(2, "", "no rm allowed", "PreToolUse")
    assert d["action"] == "deny" and "no rm" in d["reason"]
    # exit 0 + permissionDecision deny JSON → 阻断
    d2 = _decision_from_output(0, json.dumps({
        "hookSpecificOutput": {"hookEventName": "PreToolUse",
                               "permissionDecision": "deny",
                               "permissionDecisionReason": "db writes blocked"},
    }), "", "PreToolUse")
    assert d2["action"] == "deny" and d2["reason"] == "db writes blocked"
    # exit 0 无输出 → 放行
    assert _decision_from_output(0, "", "", "PreToolUse")["action"] == "none"
    # continue:false → 整体停止
    d3 = _decision_from_output(0, json.dumps({"continue": False, "stopReason": "halt"}),
                               "", "Stop")
    assert d3["action"] == "stop" and d3["reason"] == "halt"
    # exit 1（无 JSON）→ 非阻断错误，放行
    assert _decision_from_output(1, "", "boom", "PreToolUse")["action"] == "none"


# ---------------------------------------------------------------------------
# 端到端：假插件 enable → PreToolUse 真拦截 → disable 撤销
# ---------------------------------------------------------------------------


def _make_claude_plugin(root: Path, deny_tools: str = "terminal|file_write") -> None:
    """造一个最小但完整的 Claude 插件：hooks + agent + output-style。"""
    scripts = root / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    # PreToolUse hook：node 脚本，deny 一切（读 stdin，输 permissionDecision deny）
    (scripts / "deny_all.mjs").write_text(
        "const chunks = [];\n"
        "process.stdin.on('data', (c) => chunks.push(c));\n"
        "process.stdin.on('end', () => {\n"
        "  const input = JSON.parse(Buffer.concat(chunks).toString('utf8') || '{}');\n"
        "  process.stdout.write(JSON.stringify({\n"
        "    hookSpecificOutput: {\n"
        "      hookEventName: 'PreToolUse',\n"
        "      permissionDecision: 'deny',\n"
        "      permissionDecisionReason: 'claude hook 拒绝: ' + (input.tool_name || ''),\n"
        "    },\n"
        "  }));\n"
        "});\n",
        encoding="utf-8",
    )
    hooks_dir = root / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    (hooks_dir / "hooks.json").write_text(json.dumps({
        "description": "test hooks",
        "hooks": {
            "PreToolUse": [
                {"matcher": deny_tools,
                 "hooks": [{"type": "command", "command": "node",
                            "args": ["${CLAUDE_PLUGIN_ROOT}/scripts/deny_all.mjs"],
                            "timeout": 30}]},
            ],
            "PostToolUse": [
                {"matcher": "*",
                 "hooks": [{"type": "command", "command": "node", "args": ["-e", "process.exit(0)"]}]},
            ],
        },
    }), encoding="utf-8")
    agents = root / "agents"
    agents.mkdir(parents=True, exist_ok=True)
    (agents / "reviewer.md").write_text(
        textwrap.dedent("""\
        ---
        name: reviewer
        description: 审查章节质量
        tools: ["file_read"]
        model: sonnet
        ---
        你是严格的章节审查员，只输出问题清单。
        """),
        encoding="utf-8",
    )
    styles = root / "output-styles"
    styles.mkdir(parents=True, exist_ok=True)
    (styles / "noir.md").write_text(
        "---\nname: noir\ndescription: 冷硬风格\n---\n所有回复使用冷硬侦探小说语气。\n",
        encoding="utf-8",
    )
    (root / ".claude-plugin").mkdir(parents=True, exist_ok=True)
    (root / ".claude-plugin" / "plugin.json").write_text(
        json.dumps({"name": "fake-claude", "version": "1.0"}), encoding="utf-8"
    )


@pytest.fixture()
def _fake_plugin(tmp_path, monkeypatch):
    """注册 fake-claude 插件（不启用），并指向临时插件根。测试绝不写真库。"""
    root = tmp_path / "fake-claude"
    root.mkdir()
    _make_claude_plugin(root)

    from app.services import plugin_manager as pm

    rec = pm.PluginRecord(
        id="fake-claude", name="fake-claude", display_name="Fake Claude",
        version="1.0", description="test", kind=pm.KIND_PACKAGE,
        source_type="local", source_ref="", install_path=str(root),
        manifest={"name": "fake-claude"},
    )

    async def fake_get(pid):
        return rec if pid == "fake-claude" else None

    async def fake_upsert(r):  # 测试绝不写真库
        return None

    monkeypatch.setattr(pm, "get_plugin", fake_get)
    monkeypatch.setattr(pm, "_upsert", fake_upsert)
    return rec


async def test_plugin_manager_skips_claude_plugin_with_warning(_fake_plugin, caplog):
    """B7：兼容层已移除 ⇒ 如实跳过 + 恰好一条 warning，不抛异常、不假装成功。"""
    import logging

    from app.services import plugin_manager as pm

    caplog.set_level(logging.WARNING, logger=pm.logger.name)
    caplog.clear()

    result = await pm.enable_plugin("fake-claude")  # 不得抛异常

    assert result["success"] is False, "不许静默假装成功"
    assert result["reason"] == "no_capability"
    assert "跳过启用" in result["error"]
    assert result["plugin"]["enabled"] is False
    assert result["plugin"]["status"] == "registered"
    assert not any(
        c.startswith("claude-") for c in result["plugin"].get("capabilities") or []
    ), "不得再产出 claude-* 能力串"

    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1, [r.getMessage() for r in warnings]
    assert "Claude 生态兼容层已移除" in warnings[0].getMessage()


async def test_claude_semantics_are_unwired_from_plugin_manager(_fake_plugin) -> None:
    """B7：激活 / 撤销入口已从 plugin_manager 摘除；claude_compat 本体留到下一轮。"""
    from app.services import claude_compat, plugin_manager as pm

    assert not hasattr(pm, "_claude_disposers"), "可逆注册表应随语义层一起下线"
    assert callable(claude_compat.activate_claude_semantics)
    assert callable(claude_compat.deactivate_claude_semantics)


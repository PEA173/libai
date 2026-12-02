"""T-432：让助手真的干活 —— 三件事的棘轮（沙箱档位 / auto 免确认 / 人设硬规则）。

背景（用户原话）：「根本没达到 ai 工具的水平，也没打到 dsh 本体的水平」。
实测取证（2026-11-04，docs/T-432-助手真干活.md 有原始输出）：
  · 工具面是给了的（内核 stderr: tool face = 11 tools；P-05 门禁逐条放行 write/edit）；
  · 但 **bash / pwsh 一条都跑不起来**，模型拿到的原文是
    [sandbox-local windows-acl temp grant materialization failed and its cleanup also failed]
    ⇒ 换当前用户自己的临时目录同样失败 ⇒ 不是目录归属，是本部署上「临时授权材料化」不可用；
  · 于是模型只能给教程并以「需要我把代码写进去吗？」收尾 —— 用户看到的就是聊天机器人。

本文件钉住三件事：
  a 内核沙箱档位按梨侧权限档选：auto / full ⇒ danger-full-access（命令能跑），
    read_only / workspace_write ⇒ workspace-write（要窄），显式 env 改道优先；
  b auto 档写工作区内文件**不产生待审批工单**（只留审计）；
  c 三份 profile 的人设逐字带着四条硬规则（少一句就是可回退的缺口）。
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest

from app.core import agent_access_mode, ai_write_permission, dsh_bridge

REPO = Path(__file__).resolve().parents[2]
PROFILE_DIRS = ("profile-brain", "profile-brain-rw", "profile-brain-full")

# 人设必须逐字带上的四条硬规则（T-432 §4；三份 profile 同步）。
HARD_RULES = {
    "用户让你做就直接做": "【用户让你做，就直接做】",
    "先盘点手里有什么": "【先看手里有什么】",
    "只在目标环境给步骤": "【只在目标环境给步骤】",
    "不许编造工具结果": "【不许编造工具结果】",
}
REQUIRED_SENTENCES = (
    "不要用\"需要我把这套代码写出来吗？\"\"要不要我现在就建文件？\"这类反问收尾",
    "这台机器只有 Windows 一个环境",
    "你没有实际调用工具、或工具没有返回结果时，**不许**声称已经打开网页/检索/读取/写入。",
)


# ------------------------------------------------------------------ a 沙箱档位
def test_kernel_sandbox_mode_follows_access_mode():
    """auto / full 放开到 danger-full-access，其余两档保持 workspace-write。"""
    assert dsh_bridge.kernel_sandbox_mode("auto") == "danger-full-access"
    assert dsh_bridge.kernel_sandbox_mode("full") == "danger-full-access"
    assert dsh_bridge.kernel_sandbox_mode("workspace_write") == "workspace-write"
    assert dsh_bridge.kernel_sandbox_mode("read_only") == "workspace-write"


def test_kernel_sandbox_mode_defaults_narrow():
    """不认识的档位 / 未指定一律最窄 —— 拼错一个词不许把内核放开。"""
    for value in (None, "", "nonsense", "AUTO_WRONG", "danger"):
        assert dsh_bridge.kernel_sandbox_mode(value) == "workspace-write"


def test_kernel_sandbox_mode_explicit_env_wins(monkeypatch):
    """部署显式改道优先；写错的值按保守默认，不因拼错而放开。"""
    monkeypatch.setenv(dsh_bridge.KERNEL_SANDBOX_ENV, "workspace-write")
    assert dsh_bridge.kernel_sandbox_mode("auto") == "workspace-write"
    monkeypatch.setenv(dsh_bridge.KERNEL_SANDBOX_ENV, "danger-full-access")
    assert dsh_bridge.kernel_sandbox_mode("read_only") == "danger-full-access"
    monkeypatch.setenv(dsh_bridge.KERNEL_SANDBOX_ENV, "not-a-mode")
    assert dsh_bridge.kernel_sandbox_mode("auto") == "danger-full-access"


def test_build_env_injects_mode_for_auto(monkeypatch, tmp_path):
    """_build_env 真的把 danger-full-access 写进子进程 env，并压过父进程旧值。"""
    monkeypatch.setenv(dsh_bridge.PERMISSION_MODE_ENV, "workspace-write")
    monkeypatch.setattr(dsh_bridge, "_sync_profile_routes", lambda *a, **k: (True, "test"))
    monkeypatch.setattr(dsh_bridge, "_inject_provider_key", lambda *a, **k: (True, "test"))
    env, why = dsh_bridge._build_env(None, None, access_mode="auto")
    assert env is not None, why
    assert env[dsh_bridge.PERMISSION_MODE_ENV] == "danger-full-access"

    env_w, why_w = dsh_bridge._build_env(None, None, access_mode="workspace_write")
    assert env_w is not None, why_w
    assert env_w[dsh_bridge.PERMISSION_MODE_ENV] == "workspace-write"


# ------------------------------------------------------------ b auto 免确认
def test_auto_tier_never_asks_for_workspace_writes():
    """判定表：auto 档的工作区内写 / 命令 / 删除都不要求确认（只记审计）。"""
    root = str(REPO)
    for tool in ("write", "edit", "bash", "pwsh"):
        decision = agent_access_mode.judge_action(
            "auto", permission_level="WRITE", tool_name=tool, workspace_root=root,
        )
        assert decision.allowed is True, (tool, decision.to_dict())
        assert decision.requires_confirmation is False, (tool, decision.to_dict())


def test_auto_write_inside_creates_no_ticket(monkeypatch, tmp_path):
    """auto 档写工作区内文件：结论是 auto_allowed，且**不带工单**。"""
    async def fake_mode():
        return "auto"

    async def fake_root():
        return str(REPO)

    async def fake_audit(**kwargs):
        return None

    opened = []
    monkeypatch.setattr(ai_write_permission, "get_mode", fake_mode)
    monkeypatch.setattr(ai_write_permission, "effective_workspace_root", fake_root)
    monkeypatch.setattr(ai_write_permission, "audit_write_decision", fake_audit)
    monkeypatch.setattr(ai_write_permission.write_tickets, "open", lambda **kw: opened.append(kw))

    result = asyncio.run(ai_write_permission.decide_write(
        tool="write",
        arguments={"file_path": "docs/t432-probe.md", "content": "x"},
        profile="lzh-assistant", tier="global", session_id="t432-test",
    ))
    assert result["allowed"] is True
    assert result["code"] == "auto_allowed"
    assert "ticket" not in result["data"]
    assert opened == []


# --------------------------------------------------------------- c 人设硬规则
@pytest.mark.parametrize("profile_dir", PROFILE_DIRS)
def test_persona_carries_hard_rules(profile_dir):
    """三份 profile 的 personaPrefix 逐字带着四条硬规则与三句必须的话。"""
    patch = (REPO / "dsh" / "lzh-plugin" / profile_dir / "cordis.patch.yml").read_text(
        encoding="utf-8"
    )
    persona_start = patch.index("personaPrefix:")
    persona = patch[persona_start:]
    for label, text in HARD_RULES.items():
        assert text in persona, f"{profile_dir} 缺「{label}」"
    for sentence in REQUIRED_SENTENCES:
        assert sentence in persona, f"{profile_dir} 缺：{sentence[:40]}"


@pytest.mark.parametrize("profile_dir", PROFILE_DIRS)
def test_persona_does_not_forbid_engineering_work(profile_dir):
    """人设不许把通用工程任务挡回去：不许出现「只做小说相关」这类限制。"""
    patch = (REPO / "dsh" / "lzh-plugin" / profile_dir / "cordis.patch.yml").read_text(
        encoding="utf-8"
    )
    persona = patch[patch.index("personaPrefix:"):]
    for banned in ("只做小说", "与小说无关的不要", "不要处理代码", "只回答写作问题"):
        assert banned not in persona, f"{profile_dir} 含限制句：{banned}"

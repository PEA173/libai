# -*- coding: utf-8 -*-
"""T-431：用户让你做就直接做（不许只给教程 + 反问"要不要我做"）。

病（实测复盘）：权限档 = auto、工作区已配置，用户说"写一个能读指定群聊记录的 MCP，
并连接"，模型回了一整篇教程并以「需要我把这套代码直接写到工作区目录下吗？」收尾。
auto 档的真实工具面里 fs / bash / pwsh 全是 enabled（本文件的 test_assistant_auto档… 钉住），
所以那不是"没能力"，是"有能力只讲课"。

三条边界（对应任务书 A / B / C）：
  A 人设：三份 profile 各写一段「用户让你做，就直接做 / 先看手里有什么 /
    不知道就说不知道 / 只在目标环境给步骤」，逐字断言（本文件 test_assistant_persona_*）。
  B 能力：auto 档与 workspace_write 同宽（工作区内写 + 命令可用、免确认），工作区外仍拒；
    工具面来自 lzh-brain-rw 的 profile 模板（逐条 disabled: false）。
  C 可验证性：零工具调用却声称"已写入 / 建好了 / 装上了" ⇒ detect_unverified_claims 判真。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from app.core import agent_access_mode as am
from app.core import dsh_bridge, dsh_profile

REPO = Path(__file__).resolve().parents[2]

# 三档 profile → 仓库模板目录（与 dsh_profile.TIER_TEMPLATES 同源，这里只做定位）
TIER_DIRS = {
    "read_only": "profile-brain",
    "workspace_write": "profile-brain-rw",
    "auto": "profile-brain-rw",
    "full": "profile-brain-full",
}

# 「用户让你做，就直接做」四条规则的小标题：三份 profile 都必须逐字带上
RULE_HEADINGS = (
    "【用户让你做，就直接做】",
    "【先看手里有什么】",
    "【不知道就说不知道】",
    "【只在目标环境给步骤】",
)


def _persona(tier_or_dir: str) -> str:
    name = TIER_DIRS.get(tier_or_dir, tier_or_dir)
    text = (REPO / "dsh" / "lzh-plugin" / name / "cordis.patch.yml").read_text(encoding="utf-8")
    data = yaml.safe_load(text)
    entries = [e for e in data if isinstance(e, dict) and e.get("id") == "system-prompt"]
    assert entries, f"{name} 里没有 system-prompt 段"
    return str(entries[0]["config"]["personaPrefix"])


# ---------------------------------------------------------------- A 人设（三份逐字）
@pytest.mark.parametrize("tier", ["read_only", "workspace_write", "full"])
def test_assistant_persona_三份profile都有四条新规则(tier):
    persona = _persona(tier)
    for heading in RULE_HEADINGS:
        assert heading in persona, f"{tier} 的人设缺 {heading}"


@pytest.mark.parametrize("tier", ["read_only", "workspace_write", "full"])
def test_assistant_persona_反问式收尾被明确禁止(tier):
    persona = _persona(tier)
    # 规则必须是"不要用…反问收尾"，而不是把反问句当模板教给模型
    assert "需要我把这套代码写出来吗？" in persona
    assert "不要用" in persona and "反问收尾" in persona
    # 目标环境：只有 Windows，不给 Linux / Cursor / VS Code 的通用配置
    assert "Windows" in persona
    assert "Linux" in persona and "不要塞" in persona
    assert "Cursor" in persona and "VS Code" in persona


@pytest.mark.parametrize("tier", ["read_only", "workspace_write", "full"])
def test_assistant_persona_先看外部服务连接不教手改配置(tier):
    persona = _persona(tier)
    assert "外部服务连接" in persona
    assert "stdio" in persona and "streamable_http" in persona
    assert "mcpServers" in persona
    assert "不要" in persona.split("mcpServers")[0][-80:], "mcpServers 那句必须是禁止手改"


def test_assistant_persona_只读档如实说没有写文件能力():
    read_only = _persona("read_only")
    assert "我这里没有写文件能力，只能给你方案" in read_only
    # 只读档不许出现"能在工作区里建文件"这类越档承诺
    assert "这一档能在工作区里" not in read_only


def test_assistant_persona_写档与全档都说先动手再提问():
    for tier in ("workspace_write", "full"):
        persona = _persona(tier)
        assert "不是让你教他做" in persona
        # 先落地文件，再问"必须他本人决定"的信息 —— 这是"只给教程"的直接对症条款
        assert "先把能跑的第一版落成文件" in persona
        assert "问在动手之后" in persona
        assert "那是让他替你干活" in persona
    # 完全权限档保留"破坏性动作先说清"的例外，工作区档不写全档的例外
    assert "唯一的例外是破坏性动作" in _persona("full")
    assert "唯一的例外是破坏性动作" not in _persona("workspace_write")


def test_assistant_persona_完全权限档不说做不到():
    full = _persona("full")
    for claim in ("不能修改任何文件", "不能运行命令", "不能联网"):
        assert claim not in full, f"完全权限档人设又写回了只读档的话：{claim}"


@pytest.mark.parametrize("tier", ["workspace_write", "full"])
def test_assistant_persona_写档与全档明示通过工具网关直接部署连接MCP(tier):
    """防回退：禁止让具备工具能力的助手把 MCP 挂载推给用户去设置页手动点。"""
    persona = _persona(tier)
    assert "lzh_tools_search" in persona
    assert "lzh_tools_call" in persona
    assert "mcp_deploy_custom_server" in persona
    assert "mcp_add_server" in persona
    assert "不要只教用户去点界面" in persona


# ---------------------------------------------------------------- B 能力（auto 工具面）
def test_assistant_auto档工具面与workspace_write同宽():
    assert dsh_bridge.ACCESS_MODE_ALLOWS["auto"] == dsh_bridge.ACCESS_MODE_ALLOWS["workspace_write"]
    face = dsh_bridge.ACCESS_MODE_ALLOWS["auto"]
    for provider in ("tool-fs", "tool-bash", "tool-pwsh", "tool-working-directory"):
        assert provider in face, f"auto 档缺 {provider}"
    assert "mcp-resources" not in face, "auto 档不该开系统级 MCP 调用面"


def test_assistant_auto档落到的profile真的开了文件与终端():
    assert dsh_profile.profile_for_access_mode("auto") == "lzh-brain-rw"
    text = (REPO / "dsh" / "lzh-plugin" / "profile-brain-rw" / "cordis.patch.yml").read_text(
        encoding="utf-8"
    )
    flags: dict[str, bool] = {}
    # 逐条读 profile 的 disabled 声明（极简解析：不引入新依赖）
    cur = None
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("- id: "):
            cur = s[len("- id: "):].strip()
            flags.setdefault(cur, False)
        elif cur and s.startswith("disabled:"):
            flags[cur] = "true" in s
    for provider in ("tool-fs", "tool-bash", "tool-pwsh", "tool-working-directory"):
        assert flags.get(provider) is False, f"lzh-brain-rw 把 {provider} 关掉了"
    assert flags.get("mcp-resources") is True


def test_gate_auto档工作区内写放行且免确认(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    decision = am.judge_action(
        "auto", permission_level="WRITE", tool_name="write", workspace_root=str(root)
    )
    assert decision.allowed is True
    assert decision.requires_confirmation is False, "auto 档工作区内写不该再要确认"
    assert decision.action == am.ACTION_WRITE_INSIDE


def test_gate_auto档命令可用_没配工作区则拒(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    ok = am.judge_action(
        "auto", permission_level="EXECUTE", tool_name="bash", workspace_root=str(root)
    )
    assert ok.allowed is True and ok.requires_confirmation is False
    missing = am.judge_action(
        "auto", permission_level="EXECUTE", tool_name="bash", workspace_root=""
    )
    assert missing.allowed is False
    assert missing.code == am.CODE_WORKSPACE_NOT_CONFIGURED


def test_gate_auto档工作区外要问一次(tmp_path):
    """T-443（D1-3）：自动执行档的越界写 = 「放行 + 问你一次」，不再是硬拒。

    依据本体同名档的定义：permission-presets 的 auto = (danger-full-access, ask)，
    沙箱放开不等于不再问。硬拒（改动前）与免确认（内核审批被压成 never）都不对。
    """
    root = tmp_path / "ws"
    root.mkdir()
    decision = am.judge_action(
        "auto",
        permission_level="WRITE",
        tool_name="write",
        workspace_root=str(root),
        outside_workspace=True,
    )
    assert decision.allowed is True
    assert decision.requires_confirmation is True
    assert decision.code == "outside_workspace_confirmed"


def test_gate_auto档文件围栏按真实路径判(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    inside = am.check_workspace_fences(
        "write", {"file_path": str(root / "a.txt")}, access_mode="auto", workspace_root=str(root)
    )
    assert inside is None, f"工作区内被围栏拒了：{inside}"
    outside = am.check_workspace_fences(
        "write",
        {"file_path": str(tmp_path / "escape.txt")},
        access_mode="auto",
        workspace_root=str(root),
    )
    assert isinstance(outside, dict) and outside.get("code") == am.CODE_WORKSPACE_DENIED


# ---------------------------------------------------------------- C 可验证性
@pytest.mark.parametrize(
    "claim",
    [
        "我已经写入 backend/mcp/wechat.ts 了，路径在下面。",
        "建好了，文件在 dsh/mcp/wechat-server.ts。",
        "已安装 wechaty 依赖，跑一次就能连上。",
        "那个 MCP 我已经创建好了，配置也改好了。",
    ],
)
def test_assistant_零工具调用却声称做完就是未验证(claim):
    assert dsh_bridge.detect_unverified_claims(claim, 0) is True


def test_assistant_真调了工具就不算未验证():
    claim = "我已经写入 backend/mcp/wechat.ts 了。"
    assert dsh_bridge.detect_unverified_claims(claim, 3) is False


@pytest.mark.parametrize(
    "text",
    [
        "要不要我现在就建文件？你说一声我就动手。",
        "这个 MCP 的配置分三步，第一步先建一个目录。",
        "好",
    ],
)
def test_assistant_反问与设想句不算未验证声明(text):
    assert dsh_bridge.detect_unverified_claims(text, 0) is False

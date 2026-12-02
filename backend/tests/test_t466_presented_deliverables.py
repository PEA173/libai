"""T-466：产物回流 —— 内核 present 投递（deliverables/presented）的归一化与工具面接线。

本文件只锁三件事，全部与本任务的改动一一对应：
  ① 内核投影出来的 presented 帧能被 parse_dsh_event 认出来，且**只**在真有文件时产出；
  ② 三档 profile 的静态文本里，tool-present 只在工作区/完全档放开、只读档没有；
  ③ 能力闸门的判据（ACCESS_MODE_ALLOWS）与 profile 的声明两边一致 —— 挂着却判越界、
     或者允许集里有却没挂，都是两套边界。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.core import dsh_bridge

REPO = Path(__file__).resolve().parents[2]
PLUGIN_DIR = REPO / "dsh" / "lzh-plugin"


# --------------------------------------------------------------- ① 事件归一化
def _surface(template: str) -> tuple[set[str], set[str]]:
    """该 profile 声明的**工具提供方**（口径与 dsh_bridge._profile_tool_surface 一致）。"""
    text = (PLUGIN_DIR / template / "cordis.patch.yml").read_text(encoding="utf-8")
    enabled: set[str] = set()
    disabled: set[str] = set()
    for entry in dsh_bridge._parse_patch_entries(text):
        pid = str(entry.get("id") or "").strip()
        if not pid or not (pid.startswith("tool-") or pid in ("plan-mode", "mcp-resources")):
            continue
        if str(entry.get("disabled") or "").strip().lower() in ("true", "yes", "1"):
            disabled.add(pid)
        else:
            enabled.add(pid)
    return enabled, disabled


def test_presented_帧被归一化成_presented_事件() -> None:
    events = dsh_bridge.parse_dsh_event(
        {
            "type": "presented",
            "turn": 2,
            "callId": "call-9",
            "files": [
                {"path": "G:/workspace/第一章大纲.md", "description": "一到三章"},
                {"path": "G:/workspace/人物表.md"},
            ],
        }
    )
    assert len(events) == 1
    event = events[0]
    assert event["type"] == "presented"
    assert event["turn"] == 2
    assert event["tool_call_id"] == "call-9"
    assert [f["path"] for f in event["files"]] == [
        "G:/workspace/第一章大纲.md",
        "G:/workspace/人物表.md",
    ]
    assert event["files"][0]["description"] == "一到三章"
    # 没有 description 的条目不许凭空补一个空串出来（界面据此判"有没有说明"）
    assert "description" not in event["files"][1]


def test_没有文件就不下发_presented() -> None:
    """空投递 / 全是废条目 ⇒ 一条事件都不产出：画布该保持空态，不能靠空帧撑内容。"""
    assert dsh_bridge.parse_dsh_event(
        {"type": "presented", "turn": 1, "callId": "c", "files": []}
    ) == []
    assert dsh_bridge.parse_dsh_event(
        {"type": "presented", "turn": 1, "callId": "c", "files": [{"path": "   "}, "junk", 3]}
    ) == []
    assert dsh_bridge.parse_dsh_event({"type": "presented", "turn": 1, "callId": "c"}) == []


def test_presented_清单有上限_描述被截断() -> None:
    files = [{"path": f"f{i}.md", "description": "长" * 500} for i in range(40)]
    events = dsh_bridge.parse_dsh_event(
        {"type": "presented", "turn": 1, "callId": "c", "files": files}
    )
    assert len(events) == 1
    assert len(events[0]["files"]) == dsh_bridge._PRESENTED_MAX_FILES
    assert len(events[0]["files"][0]["description"]) == dsh_bridge._PRESENTED_DESC_LIMIT


def test_未识别的内核事件仍然走_other_不硬塞成_presented() -> None:
    events = dsh_bridge.parse_dsh_event({"type": "deliverables/other", "files": [{"path": "a"}]})
    assert events[0]["type"] == "other"
    assert events[0]["dsh_type"] == "deliverables/other"


# ------------------------------------------------------- ② 三档 profile 的声明
@pytest.mark.parametrize("template", ["profile-brain-rw", "profile-brain-full"])
def test_工作区与完全档真的插入了_tool_present(template: str) -> None:
    enabled, disabled = _surface(template)
    assert "tool-present" in enabled, f"{template} 没放开 tool-present：{sorted(enabled)}"
    assert "tool-present" not in disabled


def test_只读档没有_tool_present() -> None:
    """只读档要有写产物的能力才能产物投递 —— 本档压根不挂，模型侧看不到这个工具。"""
    enabled, disabled = _surface("profile-brain")
    assert "tool-present" not in enabled
    assert "tool-present" not in disabled
    assert "tool-present" not in dsh_bridge.ACCESS_MODE_ALLOWS["read_only"]


def test_允许集与声明两边一致() -> None:
    """挂着却判越界（或允许集里有却没挂）都是两套边界：这里按档逐条对齐。"""
    for template, mode in (
        ("profile-brain", "read_only"),
        ("profile-brain-rw", "workspace_write"),
        ("profile-brain-full", "full"),
    ):
        enabled, _ = _surface(template)
        allowed = dsh_bridge.ACCESS_MODE_ALLOWS[mode]
        out_of_scope = sorted(enabled - allowed)
        assert not out_of_scope, f"{template}（{mode}）越出本档允许集：{out_of_scope}"
        assert ("tool-present" in enabled) == ("tool-present" in allowed), (
            f"{template} 与 {mode} 的允许集对 tool-present 说法不一"
        )


def test_present_工具在工具面契约之外不改写面() -> None:
    """present 只登记文件、不改我们的领域写面：写面必须仍是那两条，别顺手扩权。"""
    face = json.loads((PLUGIN_DIR / "tool-face.json").read_text(encoding="utf-8"))
    assert face["write_tools"] == ["save_chapter_content", "outline.update"]

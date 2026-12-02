# -*- coding: utf-8 -*-
"""T-347：确认卡片的公开视图（工单要多说清楚"AI 到底要干什么"）。

覆盖：
  ① action_kind 工具 → 动作类型映射表（新增工具忘归类 ⇒ other，不崩）
  ② 命令原文逐字返回（不受 arguments_summary 的 120 字剪影影响）
  ③ 工作目录取不到就是 None（不编）
  ④ expires_in_s 用服务端时钟 _now() 算
  ⑤ 加法式字段：旧键一个不少（向后兼容）
  ⑥ 16K 硬上限：显式 truncated + original_length，不静默截断
  ⑦ target_exists：新增 / 已有 / 无落点三种
"""
from __future__ import annotations

from pathlib import Path

import pytest

from app.core import ai_write_permission as awp


def _ticket(tool: str, arguments: dict, *, target_path: str = "",
            expires_at: float = 0.0) -> awp.WriteTicket:
    return awp.WriteTicket(
        ticket_id="wt-t347",
        tool=tool,
        arguments=arguments,
        fingerprint=awp.args_fingerprint(tool, arguments),
        summary=awp.arguments_summary(tool, arguments),
        target_path=target_path,
        created_at=1000.0,
        expires_at=expires_at,
    )


# ① 工具 → 动作类型
@pytest.mark.parametrize("tool,expected", [
    ("bash", awp.ACTION_COMMAND),
    ("pwsh", awp.ACTION_COMMAND),
    ("terminal_send", awp.ACTION_COMMAND),
    ("write", awp.ACTION_WRITE),
    ("notebook_edit", awp.ACTION_WRITE),
    ("edit", awp.ACTION_EDIT),
    ("str_replace_editor", awp.ACTION_EDIT),
    ("delete", awp.ACTION_DELETE),
    ("delete_file", awp.ACTION_DELETE),
    ("some_future_tool", awp.ACTION_OTHER),
    ("", awp.ACTION_OTHER),
])
def test_action_kind_table(tool, expected):
    assert awp.action_kind(tool) == expected
    # 大写/带空格也要认（工具名来自模型的调用，不保证干净）
    assert awp.action_kind(("  " + tool.upper() + " ").strip()) == expected


# ② 命令原文逐字返回
def test_command_full_text_is_not_clipped():
    command = "git status --short && " + " && ".join("echo 第%d步" % i for i in range(40))
    assert len(command) > 300
    ticket = _ticket("bash", {"command": command, "cwd": "G:/workspace"})
    public = ticket.to_public()
    assert public["command"] == command, "命令原文必须逐字返回"
    assert len(public["command"]) > 120, "不能退化成 summary 那种 120 字剪影"
    assert public["action_kind"] == awp.ACTION_COMMAND


def test_command_and_cwd_only_for_command_tools():
    public = _ticket("write", {"file_path": "a.txt", "content": "x", "command": "rm -rf /"}).to_public()
    assert public["command"] == "", "写文件工具不该冒出一条命令原文"


# ③ 工作目录不编
@pytest.mark.parametrize("arguments,expected", [
    ({"command": "ls", "cwd": "G:/work"}, "G:/work"),
    ({"command": "ls", "workdir": "G:/work2"}, "G:/work2"),
    ({"command": "ls"}, None),
    ({"command": "ls", "cwd": "   "}, None),
])
def test_cwd_missing_is_none(arguments, expected):
    assert _ticket("bash", arguments).to_public()["cwd"] == expected


# ④ 剩余时间是服务端时钟算的
def test_expires_in_s_uses_server_clock(monkeypatch):
    monkeypatch.setattr(awp, "_now", lambda: 1000.0)
    ticket = _ticket("bash", {"command": "ls"}, expires_at=1120.0)
    assert ticket.to_public()["expires_in_s"] == pytest.approx(120.0)

    monkeypatch.setattr(awp, "_now", lambda: 5000.0)
    assert ticket.to_public()["expires_in_s"] == 0.0, "过期后不返回负数"


# ⑤ 向后兼容：旧键一个不少
def test_legacy_keys_still_present():
    public = _ticket("write", {"file_path": "backend/data/t347/demo.txt", "content": "梨最好食"},
                     target_path="backend/data/t347/demo.txt").to_public()
    for key in ("ticket_id", "tool", "tool_label", "summary", "target_path", "status",
                "status_text", "created_at", "expires_at", "single_use"):
        assert key in public, key
    assert public["single_use"] is True
    assert public["summary"], "摘要仍然要给（日志/旧消费方在用）"
    # 老摘要照旧是按 120 字裁剪的剪影
    assert all(len(line) <= 130 for line in public["summary"])


# ⑥ 16K 硬上限：显式标注，不静默截断
def test_long_argument_is_truncated_with_flags():
    long_content = "梨" * (awp.MAX_PUBLIC_ARG_CHARS + 500)
    public = _ticket("write", {"file_path": "a.txt", "content": long_content}).to_public()
    assert len(public["arguments"]["content"]) == awp.MAX_PUBLIC_ARG_CHARS
    assert public["arguments_truncated"] is True
    assert public["arguments_original_length"] > awp.MAX_PUBLIC_ARG_CHARS
    assert public["arguments"]["file_path"] == "a.txt", "短字段不受长字段牵连"


def test_short_argument_is_not_truncated():
    public = _ticket("write", {"file_path": "a.txt", "content": "短内容"}).to_public()
    assert public["arguments_truncated"] is False
    assert public["arguments"]["content"] == "短内容"
    assert public["arguments_original_length"] > 0


# ⑦ target_exists
def test_target_exists_three_states(tmp_path):
    missing = str(tmp_path / "nope.txt")
    existing = tmp_path / "here.txt"
    existing.write_text("x", encoding="utf-8")

    assert _ticket("write", {"file_path": missing}, target_path=missing).to_public()["target_exists"] is False
    assert _ticket("write", {"file_path": str(existing)}, target_path=str(existing)).to_public()["target_exists"] is True
    assert _ticket("bash", {"command": "ls"}).to_public()["target_exists"] is None


def test_public_arguments_handles_non_string_values():
    public = _ticket("bash", {"command": "ls", "timeout": 30, "env": {"A": "1"}}).to_public()
    assert public["arguments"]["timeout"] == 30
    assert public["arguments"]["env"] == {"A": "1"}

# ⑧ 越界风险信号（风险提示里"会写入工作区之外的路径"由此而来）
def test_touches_outside_workspace_for_target_path(tmp_path):
    inside = awp.WORKSPACE_ROOT / "backend" / "data" / "t347" / "in.txt"
    assert awp.touches_outside_workspace("write", {}, str(inside)) is False

    outside = tmp_path / "outside.txt"
    assert awp.touches_outside_workspace("write", {"file_path": str(outside)}) is True


def test_touches_outside_workspace_for_command_paths():
    outside_cmd = "cat C:/Windows/System32/drivers/etc/hosts"
    assert awp.touches_outside_workspace("bash", {"command": outside_cmd}) is True
    assert awp.touches_outside_workspace("bash", {"command": "git status --short"}) is False


def test_touches_outside_workspace_is_reported_on_ticket(tmp_path):
    outside = str(tmp_path / "x.txt")
    public = _ticket("write", {"file_path": outside}, target_path=outside).to_public()
    assert public["touches_outside_workspace"] is True
    inside_public = _ticket("bash", {"command": "ls"}).to_public()
    assert inside_public["touches_outside_workspace"] is False

"""Harness 本地机制回归（B7 之后保留的那一半）。

B7 把旧底座四个模块整包删掉（harness_boot / plugin_kernel / plugin_loader /
plugin_builtins），本文件原来守护的「一切皆插件」内核语义随之消失：34 条用例里
27 条靠 boot() / plugin_kernel 装配插件世界，已随底座一起删除。

留下的 7 条测的都是**仍然活着**的本地机制：
- 会话投影增量折叠（session_projection）；
- 能力接缝：世界切换 / 定义先行（capability_seams）；
- 网关包装可重入（llm_helper 不自递归）；
- 推理留痕（工具 schema 与轮次/步骤关联）；
- ACL 受限执行世界真跑（条件式，依赖不齐才 skip）；
- 权限门按 DSH preset 放行。
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from app.core import capability_seams, session_projection
from app.core.capability_seams import (
    Consumer,
    IncompleteSeamError,
    MissingProviderError,
    SeamRegistry,
    ServiceDefinition,
    ServiceProvider,
    build_default_registry,
)
from app.core.session_projection import ProjectionRegistry, ProjectionUnit


def test_projection_folds_incrementally(monkeypatch) -> None:
    events: list[dict] = []
    monkeypatch.setattr(session_projection, "read", lambda sid: list(events))

    folded: list[int] = []

    def fold(state: int, ev: dict) -> int:
        folded.append(1)
        return state + 1

    registry = ProjectionRegistry()
    registry.register(ProjectionUnit("counter", lambda: 0, fold))

    events.extend([{"type": "a"}, {"type": "b"}])
    assert registry.state_of("s1", "counter") == 2
    assert len(folded) == 2

    events.append({"type": "c"})
    assert registry.state_of("s1", "counter") == 3
    assert len(folded) == 3, "水位之后只应折叠新增的那一条"

    with pytest.raises(session_projection.MissingProjectionError):
        registry.state_of("s1", "absent")


# ---------------------------------------------------------------------------
# 机制③：能力接缝（definition / provider / consumer + 世界切换）
# ---------------------------------------------------------------------------


def test_seam_world_switch_migrates_providers() -> None:
    registry = build_default_registry()
    assert registry.world == "local"
    assert registry.get("fs") is not None

    registry.set_world("sandbox")
    assert registry.world == "sandbox"

    with pytest.raises(PermissionError):
        registry.get("fs").read_text("C:/Windows/System32/drivers/etc/hosts")

    with pytest.raises(MissingProviderError):
        registry.set_world("no-such-world")


def test_seam_requires_definition_first() -> None:
    registry = SeamRegistry()
    with pytest.raises(IncompleteSeamError):
        registry.provide(ServiceProvider(name="p", definition="ghost", world="local", impl=object()))
    with pytest.raises(IncompleteSeamError):
        registry.consume(Consumer(name="c", definition="ghost"))

    registry.define(ServiceDefinition(name="fs", methods=("read_text",), description="文件系统"))
    assert registry.complete_seams() == []  # provider/consumer 未齐 → 不算完整 seam


# ---------------------------------------------------------------------------
# 机制⑥：四层合成 + 补丁持久化 + 热禁用
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# 机制②（Model-visible means logged）：工具 schema 与轮次关联都必须留痕
# ---------------------------------------------------------------------------


async def test_inference_journal_records_tools_and_turn_step(tmp_path, monkeypatch) -> None:
    from app.core import inference_journal, session_journal

    journal_dir = tmp_path / "inference"
    monkeypatch.setattr(inference_journal, "JOURNAL_DIR", journal_dir)
    monkeypatch.setattr(inference_journal, "_ENABLED", True)

    session_journal.set_current_session("s-test")
    session_journal.set_current_turn("t1")
    session_journal.set_current_step("st2")
    try:
        await inference_journal.log_inference(
            request_id="req-1",
            provider="deepseek",
            model="m",
            messages=[{"role": "user", "content": "hi"}],
            response="ok",
            temperature=0.9,
            top_p=0.95,
            max_tokens=100,
            tools=[{
                "type": "function",
                "function": {
                    "name": "write_chapter",
                    "description": "写章节",
                    "parameters": {"type": "object",
                                   "properties": {"novel_id": {}, "content": {}},
                                   "required": ["content"]},
                },
            }],
            tool_choice="auto",
        )
    finally:
        session_journal.set_current_turn("")
        session_journal.set_current_step("")
        session_journal.set_current_session("")

    rows = inference_journal.query_recent(limit=1)
    assert rows, "推理日志必须落盘"
    rec = rows[0]
    assert rec["session_id"] == "s-test" and rec["turn_id"] == "t1" and rec["step_id"] == "st2"
    assert rec["tool_count"] == 1
    assert rec["tools"][0]["name"] == "write_chapter"
    assert rec["tools"][0]["params"] == ["content", "novel_id"]
    assert rec["tool_choice"] == "auto"


# ---------------------------------------------------------------------------
# 机制③：接缝在**执行前**生效（不是只存在于报表里）
# ---------------------------------------------------------------------------




_ACL_RUNNER = Path(__file__).resolve().parents[1] / "app" / "services" / "dsh_acl_sandbox.mjs"


def _acl_sandbox_skip_reason() -> str:
    """ACL 受限执行世界真正的依赖是否齐备；不齐时给出可核对的 reason（绝不无条件 skip）。

    模块定位不再自己解析 runner 脚本默认值（T-073 已删掉写死的默认根），
    改调 capability_seams.resolve_acl_module_path()：与 runner 同一条规则，
    且 reason 里的路径是绝对路径，不会退化成相对路径。
    """
    module, reason = capability_seams.resolve_acl_module_path()
    if module is None:
        return (
            f"DSH Windows ACL sandbox 模块不可用：{reason}；"
            f"runner（绝对路径 {_ACL_RUNNER}）需要 import 该模块才能起受限进程，"
            "因此当前环境没有可测的受限执行世界（条件式：模块就位即真跑）"
        )
    if not shutil.which(os.environ.get("NODE_BINARY") or "node"):
        return (
            f"node 不可用：ACL runner（{_ACL_RUNNER}）需要 node 才能启动受限进程，"
            f"模块已就位但无法验证：{module}"
        )
    return ""


_ACL_SKIP_REASON = _acl_sandbox_skip_reason()


@pytest.mark.skipif(bool(_ACL_SKIP_REASON), reason=_ACL_SKIP_REASON or "ACL sandbox 依赖不满足")
def test_sandbox_shell_runs_in_windows_acl() -> None:
    """P1-8：SandboxShell 真实走 DSH ACL sandbox，而不是直接拒绝。"""
    from app.core.capability_seams import SandboxShell

    result = SandboxShell().run(
        [r"C:\Windows\System32\cmd.exe", "/c", "echo", "acl-ok"], timeout=30
    )
    assert result["returncode"] == 0, result["stderr"]
    assert "acl-ok" in result["stdout"]


def test_dsh_style_permission_presets() -> None:
    """P0-5/P1-8：权限门按 DSH preset 自动放行。"""
    from app.core.assistant_tool_loop import permission_allows_auto

    assert permission_allows_auto("READ", "read-only") is True
    assert permission_allows_auto("WRITE", "read-only") is False
    assert permission_allows_auto("WRITE", "workspace-write") is True
    assert permission_allows_auto("SYSTEM", "workspace-write") is False
    assert permission_allows_auto("SYSTEM", "danger-full-access") is True

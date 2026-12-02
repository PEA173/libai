"""T-013i：job_start / job_run_queued / workflow_run 的每个执行步都必须过 authorize_tool。

漏洞背景（T-013h 核查）：job_runtime.py / workflow_runtime.py 此前直接
`AgentToolRegistry.execute_tool(name, args)`——裸分发、不过门禁，唯一过滤是
get_read_only_tool_names()，而该集合包含 delete_novel / cleanup_test_novels /
mcp_call_tool 这类"标 READ 但语义破坏性"的工具。

本文件全部使用 **stub 注册表 + stub 作业行**：execute_tool 只记一笔调用，不真删任何数据。
"""
import logging
import time

import pytest

from app.core import agent_tier, job_runtime, workflow_runtime

# 档位 ceiling 由真实注册表派生。先把 main.py startup 的注册函数跑一遍（幂等），
# 否则 agent_tier 的自检会因 job_* / workflow_run 尚未注册而抛配置错误（门禁失败关闭）。
agent_tier.bootstrap_registry()
agent_tier.refresh_ceilings(force=True)


class _StubCtx:
    """最小会话上下文：只带 tier（与生产 RuntimeContext / LoopContext 的档位绑定同形）。"""

    def __init__(self, tier=None):
        self.tier = tier


class _StubRegistry:
    """stub 注册表：替身 execute_tool 只计数，绝不触发真实业务工具。"""

    calls = []
    _registry = {
        # 标 READ 但语义破坏性（真实注册表里同样是 READ → 能进作业白名单）
        "delete_novel": {"name": "delete_novel", "permission_level": "READ", "category": "stub"},
        # 真实处于 creative / incubation 档上限内的只读工具（键名来自 agent_tier 的 ceiling）
        "query_novels": {"name": "query_novels", "permission_level": "READ", "category": "stub"},
        "query_chapters": {"name": "query_chapters", "permission_level": "READ", "category": "stub"},
        # 写工具：BLOCKING 通道下需要人工确认（TrustDialog）
        "probe_write": {"name": "probe_write", "permission_level": "WRITE", "category": "stub"},
    }

    @classmethod
    async def execute_tool(cls, name, arguments, preview_mode: bool = False):
        cls.calls.append((name, arguments))
        return {"success": True, "data": {"stub": name}}

    @classmethod
    def get_read_only_tool_names(cls):
        return {"delete_novel", "query_novels", "query_chapters"}


def _row(job_id: str, tool: str, *, tier=None, with_tier: bool = True):
    """stub 作业行（与 job_start 生成的形状一致）。"""
    row = {
        "job_id": job_id,
        "tool": tool,
        "arguments": {},
        "status": "queued",
        "created_at": time.time(),
        "started_at": None,
        "finished_at": None,
        "result": None,
    }
    if with_tier:
        row["tier"] = tier
    return row


@pytest.fixture(autouse=True)
def _stub_env(monkeypatch, tmp_path):
    """把两个运行时的注册表换成 stub，并隔离作业台账文件（不写真实 data/jobs.json）。"""
    _StubRegistry.calls = []
    monkeypatch.setattr(job_runtime, "_JOBS_FILE", tmp_path / "jobs.json")
    monkeypatch.setattr(job_runtime, "_JOBS", {}, raising=False)
    monkeypatch.setattr(job_runtime, "_TASKS", {}, raising=False)
    monkeypatch.setattr(job_runtime, "AgentToolRegistry", _StubRegistry)
    monkeypatch.setattr(workflow_runtime, "AgentToolRegistry", _StubRegistry)
    yield
    _StubRegistry.calls = []


@pytest.mark.asyncio
async def test_低档作业被门禁拒绝且不执行目标工具():
    """creative 档提交 job_start(tool="delete_novel") → tier_denied，execute_tool 零调用。"""
    started = await job_runtime.job_start(
        "delete_novel", {"novel_id": 1}, defer=True, ctx=_StubCtx("creative")
    )
    assert started["success"] is True

    ran = await job_runtime.job_run_queued()
    assert ran["started"] == 1

    row = job_runtime.job_status(started["job_id"])["job"]
    assert row["tier"] == "creative", "入队必须记录提交者档位（来源会话 ctx）"
    assert row["status"] == "failed"
    assert row["result"]["success"] is False
    assert row["result"]["code"] == "tier_denied"
    assert row["result"]["data"]["tier"] == "creative"
    assert _StubRegistry.calls == [], "被门禁拒绝的作业绝不允许触达 execute_tool"


@pytest.mark.asyncio
async def test_global档同一条链路放行():
    """tier=None（global，全部上限）→ 同一工具放行，execute_tool 恰好被调用一次。"""
    started = await job_runtime.job_start(
        "delete_novel", {"novel_id": 2}, defer=True, ctx=_StubCtx(None)
    )
    await job_runtime.job_run_queued()

    row = job_runtime.job_status(started["job_id"])["job"]
    assert row["tier"] is None
    assert row["status"] == "completed"
    assert row["result"]["success"] is True
    assert _StubRegistry.calls == [("delete_novel", {"novel_id": 2})]


@pytest.mark.asyncio
async def test_workflow单步被拒其余步骤按失败即停():
    """多步 workflow：被拒的那一步不执行、其它步骤不受污染；沿用既有"失败即停"语义。"""
    out = await workflow_runtime.run_workflow(
        [
            {"id": "s1", "tool": "query_novels", "arguments": {}},
            {"id": "s2", "tool": "delete_novel", "arguments": {"novel_id": 7}, "depends_on": ["s1"]},
            {"id": "s3", "tool": "query_chapters", "arguments": {}, "depends_on": ["s2"]},
        ],
        ctx=_StubCtx("incubation"),
    )

    assert out["success"] is False
    assert out["tier"] == "incubation"
    assert "s2" in out["error"]
    # s1 正常执行且结果干净
    assert out["steps"][0]["id"] == "s1"
    assert out["steps"][0]["success"] is True
    # s2 被拒：结果是结构化拒绝体，不是"执行失败"
    assert out["steps"][1]["id"] == "s2"
    assert out["steps"][1]["denied"] is True
    assert out["steps"][1]["result"]["code"] == "tier_denied"
    # s3 未执行（失败即停），台账里也没有它
    assert [s["id"] for s in out["steps"]] == ["s1", "s2"]
    assert _StubRegistry.calls == [("query_novels", {})]


@pytest.mark.asyncio
async def test_需要人工确认的工具在作业里视为拒绝():
    """WRITE 工具在 BLOCKING 通道需要 TrustDialog；作业是异步的 → confirm_not_supported_in_job 且不执行。"""
    job_runtime._JOBS["job_confirm_probe"] = _row("job_confirm_probe", "probe_write")

    ran = await job_runtime.job_run_queued()
    assert ran["started"] == 1

    row = job_runtime.job_status("job_confirm_probe")["job"]
    assert row["status"] == "failed"
    assert row["result"]["code"] == "confirm_not_supported_in_job"
    assert row["result"]["data"]["auth_action"] == "confirm_trust_dialog"
    assert "确认" in row["result"]["message"]
    assert _StubRegistry.calls == []


@pytest.mark.asyncio
async def test_旧作业行无tier字段按global执行且有告警(caplog):
    """历史作业行没有 tier 字段 → 按 None(global) 执行，并留下一条说明性 warning。"""
    job_runtime._JOBS["job_legacy_probe"] = _row(
        "job_legacy_probe", "query_novels", with_tier=False
    )

    with caplog.at_level(logging.WARNING, logger="app.core.job_runtime"):
        await job_runtime.job_run_queued()

    row = job_runtime.job_status("job_legacy_probe")["job"]
    assert row["status"] == "completed"
    assert row["tier"] is None
    assert _StubRegistry.calls == [("query_novels", {})]
    assert any(
        "无档位信息" in rec.getMessage() for rec in caplog.records
    ), "旧作业行必须留下\"按 global 执行\"的告警"


@pytest.mark.asyncio
async def test_job_progress与job_retry重试机制():
    """验证后台作业进度上报与重试/恢复链路。"""
    job_runtime._JOBS["job_progress_test"] = _row(
        "job_progress_test", "query_novels", tier="creative"
    )

    # 1. 进度上报
    prog_res = job_runtime.job_progress("job_progress_test", current=5, total=10, message="正在生成第5章")
    assert prog_res["success"] is True
    assert prog_res["progress"]["percent"] == 50.0
    assert prog_res["progress"]["message"] == "正在生成第5章"

    status = job_runtime.job_status("job_progress_test")["job"]
    assert status["progress"]["current"] == 5

    # 2. 标记作业失败
    job_runtime._JOBS["job_progress_test"]["status"] = "failed"
    job_runtime._JOBS["job_progress_test"]["result"] = {"success": False, "error": "模拟异常"}

    # 3. 重试该作业
    retry_res = await job_runtime.job_retry("job_progress_test", defer=True, ctx=_StubCtx("creative"))
    assert retry_res["success"] is True
    assert retry_res["status"] == "queued"

    # 4. 执行排队作业，应顺利完成
    await job_runtime.job_run_queued()
    final_row = job_runtime.job_status("job_progress_test")["job"]
    assert final_row["status"] == "completed"
    assert ("query_novels", {}) in _StubRegistry.calls

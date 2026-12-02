"""观察模式质量门禁接线测试

背景：app/services/answer_quality 这套门禁 2026-09 就存在，但主入口 validate_answer()
全项目无人调用（死代码）—— 质量下限因此完全由所选模型决定，换个供应商质量就不一致。
2026-10-20 按用户决定先以「观察模式」接入：只体检、不改写、不影响回答提交。

这里钉住观察模式的四条安全性质：
1. 结果结构稳定（available/mode/rewritten/issues…）；
2. **rewritten 恒为 False**，且正文不会被任何 "[QualityGate Note: …]" 之类的东西污染；
3. 门禁内部异常/超时时必须降级返回，绝不向上抛（不能让体检拖垮对话）；
4. 空回答直接跳过评估。
"""
import asyncio

import pytest

from app.api.ai import _assess_answer_quality, _noop_repair

LONG_ANSWER = (
    "关于 Agent Loop 引擎的用途，可以分三层理解。\n\n"
    "第一，它把复杂目标拆成可执行步骤；第二，它在子任务之间自动流转；"
    "第三，它通过工具调用闭环把结果回灌给模型。\n\n"
    "参考《别叫我恶魔》第 3 章的处理方式，先埋能力再揭示，反差会更强。"
)


@pytest.mark.asyncio
async def test_观察模式返回稳定的报告结构():
    report = await _assess_answer_quality("Agent Loop 引擎有什么用", LONG_ANSWER)
    assert report["mode"] == "observe"
    assert report["available"] is True
    assert "issues" in report and isinstance(report["issues"], list)
    # 字段必须与前端 api/ai.ts 的 quality_gate 契约对齐
    assert set(report) >= {
        "available", "mode", "rewritten", "decision", "allow_commit", "commit_action",
        "blocker_count", "major_count", "repair_count", "risk_tier", "claim_count",
        "issue_count", "issues",
    }
    assert report["decision"] in ("PASS", "PARTIAL", "FAIL")
    # 观察模式：永不阻断、永不改写
    assert report["allow_commit"] is True
    assert report["commit_action"] == "commit"
    assert report["rewritten"] is False


@pytest.mark.asyncio
async def test_没有问题时_decision_为_PASS_且计数为_0():
    """回归点：QualityReport.has_blocker/has_major 是**方法**，
    曾用 getattr(report, 'has_blocker', False) 取到永远为真的 bound method。"""
    report = await _assess_answer_quality("Agent Loop 引擎有什么用", LONG_ANSWER)
    assert report["blocker_count"] == 0
    assert report["major_count"] == 0
    assert report["issue_count"] == 0
    assert report["decision"] == "PASS"


@pytest.mark.asyncio
async def test_观察模式永不改写正文():
    report = await _assess_answer_quality("随便问问", LONG_ANSWER)
    # 最关键的一条：观察模式不得声称改写过，也不得把内部标记混进答案
    assert report["rewritten"] is False
    assert "QualityGate Note" not in LONG_ANSWER


@pytest.mark.asyncio
async def test_noop_repair_原样返回():
    """repair_fn 必须传 noop：传 None 会让 repair_controller 返回带标记的假修复文本。"""
    contract = object()
    assert await _noop_repair(LONG_ANSWER, contract, "MISSING_EVIDENCE") == LONG_ANSWER


@pytest.mark.asyncio
async def test_门禁异常时降级而不抛出(monkeypatch):
    import app.services.answer_quality.service as aq_service

    async def boom(**kwargs):
        raise RuntimeError("门禁内部炸了")

    monkeypatch.setattr(aq_service, "validate_answer", boom)
    report = await _assess_answer_quality("问题", LONG_ANSWER)
    assert report["available"] is False
    assert "门禁内部炸了" in report["error"]
    assert report["rewritten"] is False


@pytest.mark.asyncio
async def test_门禁超时时降级而不抛出(monkeypatch):
    import app.services.answer_quality.service as aq_service

    async def slow(**kwargs):
        await asyncio.sleep(30)
        return None

    monkeypatch.setattr(aq_service, "validate_answer", slow)
    # 直接把超时预算压到 0.05s，避免测试真的等 5 秒
    monkeypatch.setattr("app.api.ai._QUALITY_GATE_TIMEOUT_S", 0.05)
    report = await _assess_answer_quality("问题", LONG_ANSWER)
    assert report["available"] is False
    assert report["error"] == "评估超时"


@pytest.mark.asyncio
async def test_空回答跳过评估():
    for answer in ("", "   ", None):
        report = await _assess_answer_quality("问题", answer)
        assert report["available"] is False
        assert report["rewritten"] is False

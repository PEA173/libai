"""P0-8：DSH 路径回答质量门禁（enforce）验收用例

钉住四件事：
1. 提交裁决分级：BLOCKER / 事实来源类 MAJOR / 零工具却给链接 / 文件路径不存在 ⇒ 阻断；
   通用 evidence / completeness MAJOR 不得误伤正常对话（只标注不阻断）。
2. 轻度问题 ⇒ commit_with_disclaimer；守卫失败只标注。
3. 严重失败自动修复一次：修复版通过复核 ⇒ commit_repaired；修复失败 ⇒ block。
4. 门禁自身异常/超时 ⇒ fail-open（允许提交），不拖垮对话。
"""
import asyncio

import pytest

from app.services.answer_quality.enforcement import (
    build_enforcement_result,
    collect_severe,
    merge_guard_result,
)
from app.services.answer_quality.models import (
    AnswerContract,
    QualityReport,
    Severity,
    ValidationResult,
)


def _report(decision="PASS", verdicts=None, contract=None):
    return QualityReport(
        decision=decision,
        verdicts=list(verdicts or []),
        contract=contract or AnswerContract(task_type="chat", risk_tier="R1"),
        risk_tier="R1",
    )


def test_PASS_允许提交():
    result = build_enforcement_result(_report("PASS"))
    assert result.decision == "PASS"
    assert result.allow_commit is True
    assert result.commit_action == "commit"
    assert result.severe is False


def test_BLOCKER_阻断提交():
    verdict = ValidationResult("source_policy", Severity.BLOCKER.value, "要求官方来源但无官方证据")
    result = build_enforcement_result(_report("FAIL", [verdict]))
    assert result.decision == "FAIL"
    assert result.allow_commit is False
    assert result.commit_action == "block"
    assert result.severe is True
    assert "source_policy" in result.block_reason


def test_事实与来源类_MAJOR_阻断():
    for name in ("consistency", "factual_conflict", "source_policy"):
        verdict = ValidationResult(name, Severity.MAJOR.value, f"{name} 命中")
        result = build_enforcement_result(_report("FAIL", [verdict]))
        assert result.allow_commit is False, name
        assert result.severe is True, name


def test_通用证据_MAJOR_不误伤正常对话():
    """novel 域回答天然缺 title/author 字段、且没有 evidence_map —— 这类 MAJOR 不得阻断。"""
    verdicts = [
        ValidationResult("evidence", Severity.MAJOR.value, "2 个声明无有效证据支持"),
        ValidationResult("completeness", Severity.MAJOR.value, "缺少必要字段: title, author"),
    ]
    result = build_enforcement_result(_report("FAIL", verdicts))
    assert result.allow_commit is True
    assert result.severe is False
    assert len(result.issues) == 2


def test_INFO_不算问题():
    verdict = ValidationResult("relevance", Severity.INFO.value, "相关性检查通过")
    result = build_enforcement_result(_report("PASS", [verdict]))
    assert result.decision == "PASS"
    assert result.issues == []
    assert result.allow_commit is True


def test_MINOR_附声明提交():
    verdict = ValidationResult("freshness", Severity.MINOR.value, "时效性声明但答案中无近期日期标记")
    result = build_enforcement_result(_report("PARTIAL", [verdict]))
    assert result.allow_commit is True
    assert result.commit_action == "commit_with_disclaimer"
    assert "处细节" in result.disclaimer
    assert "freshness" not in result.disclaimer
    assert result.decision == "PARTIAL"


def test_零工具调用却给链接_阻断():
    result = build_enforcement_result(
        _report("PASS"), unverified_claims=True, tool_calls=0
    )
    assert result.allow_commit is False
    assert result.severe is True
    assert "unverified_claims" in result.block_reason
    assert collect_severe(_report("PASS"), unverified_claims=True)


def test_点名的文件路径不存在_附声明():
    result = build_enforcement_result(
        _report("PASS"), citation_missing=["backend/app/not_exists.py"]
    )
    assert result.allow_commit is True
    assert result.commit_action == "commit_with_disclaimer"
    assert "not_exists.py" in result.disclaimer


def test_零工具的研究型回答_附声明():
    contract = AnswerContract(task_type="search", risk_tier="R2", research_required=True)
    result = build_enforcement_result(_report("PASS", contract=contract), tool_calls=0)
    assert result.allow_commit is True
    assert result.commit_action == "commit_with_disclaimer"
    assert "没有经过工具核查" in result.disclaimer


def test_守卫失败只标注不阻断():
    base = build_enforcement_result(_report("PASS"))
    guard = {
        "available": True,
        "status": "fail",
        "guards_run": 3,
        "findings": [{"level": "error", "message": "人物状态与设定不符"}],
    }
    merged = merge_guard_result(base, guard)
    assert merged.allow_commit is True
    assert merged.commit_action == "commit_with_disclaimer"
    assert merged.decision == "PARTIAL"
    assert "ProseForge" not in merged.disclaimer
    assert "人物状态与设定不符" not in merged.disclaimer
    assert "[质量" not in merged.disclaimer


@pytest.mark.asyncio
async def test_门禁异常时_fail_open(monkeypatch):
    from app.api import ai as ai_api

    async def boom(user_message, answer):
        raise RuntimeError("门禁炸了")

    monkeypatch.setattr(ai_api, "_evaluate_quality_report", boom)
    payload = await ai_api._assess_answer_quality_enforced("问题", "这是一段回答")
    assert payload["available"] is False
    assert payload["allow_commit"] is True
    assert "门禁炸了" in payload["error"]


@pytest.mark.asyncio
async def test_零工具给链接_无修复_阻断(monkeypatch):
    from app.api import ai as ai_api

    async def no_repair(user_message, answer, report):
        return ""

    monkeypatch.setattr(ai_api, "_repair_answer_once", no_repair)
    payload = await ai_api._assess_answer_quality_enforced(
        "你好",
        "详细内容请看 https://example.com/fake 这里。",
        tool_calls=0,
        unverified_claims=True,
    )
    assert payload["mode"] == "enforce"
    assert payload["allow_commit"] is False
    assert payload["commit_action"] == "block"
    assert payload["repaired"] is False
    assert "unverified_claims" in payload["block_reason"]


@pytest.mark.asyncio
async def test_自动修复通过复核_commit_repaired(monkeypatch):
    from app.api import ai as ai_api

    repaired = (
        "这条链接本轮没能核实，我不把它当作依据。"
        "如果你想核对来源，可以把标题或网址发给我，我再按你给的材料整理。"
    )

    async def fixed_repair(user_message, answer, report):
        return repaired

    async def no_citations(answer):
        return {"total": 0, "verified": 0, "missing": [], "unreachable": []}

    monkeypatch.setattr(ai_api, "_repair_answer_once", fixed_repair)
    monkeypatch.setattr(ai_api, "_done_citation_fields", no_citations)
    payload = await ai_api._assess_answer_quality_enforced(
        "你好",
        "详细内容请看 https://example.com/fake 这里，我已经读过了。",
        tool_calls=0,
        unverified_claims=True,
    )
    assert payload["allow_commit"] is True
    assert payload["commit_action"] == "commit_repaired"
    assert payload["repaired"] is True
    assert payload["repaired_answer"] == repaired
    assert payload["repair_count"] == 1
    assert "自动整理修订" in payload["disclaimer"]


@pytest.mark.asyncio
async def test_自动修复后仍有链接_维持阻断(monkeypatch):
    from app.api import ai as ai_api

    still_bad = "补充说明：请访问 https://example.com/fake 查看。"

    async def bad_repair(user_message, answer, report):
        return still_bad

    async def no_citations(answer):
        return {"total": 0, "verified": 0, "missing": [], "unreachable": []}

    monkeypatch.setattr(ai_api, "_repair_answer_once", bad_repair)
    monkeypatch.setattr(ai_api, "_done_citation_fields", no_citations)
    payload = await ai_api._assess_answer_quality_enforced(
        "你好",
        "详细内容请看 https://example.com/fake 这里，我已经读过了。",
        tool_calls=0,
        unverified_claims=True,
    )
    assert payload["allow_commit"] is False
    assert payload["commit_action"] == "block"
    assert payload["repaired"] is False


@pytest.mark.asyncio
async def test_正常短回答_允许提交():
    from app.api import ai as ai_api

    payload = await ai_api._assess_answer_quality_enforced("你好", "你好！有什么可以帮你？")
    assert payload["available"] is True
    assert payload["mode"] == "enforce"
    assert payload["allow_commit"] is True
    assert payload["commit_action"] in ("commit", "commit_with_disclaimer")
    assert payload["decision"] in ("PASS", "PARTIAL")


async def _run_stream_body(payload: dict) -> str:
    """跑一遍真实 SSE 收尾链路，返回原始 SSE 文本（用于断言 quality_gate / done 帧）。"""
    from app.api.ai import _ai_chat_stream_core

    response = await _ai_chat_stream_core(payload)
    body = ""
    async for chunk in response.body_iterator:
        body += chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk
    return body


@pytest.mark.asyncio
async def test_DSH流式_done前下发阻断裁决(tmp_path, monkeypatch):
    """P0-8 接线：零工具调用却给链接 ⇒ done 前的 quality_gate 必须是 block。"""
    from app.api import ai as ai_api
    from app.core import dsh_bridge

    monkeypatch.setenv(dsh_bridge.DSH_SESSION_STORE_ENV, str(tmp_path / "s.json"))

    async def fake_stream(prompt, **kwargs):
        yield {"type": "content", "content": "详情见 https://example.com/fake 这个页面。"}
        yield {"type": "done", "engine": "dsh", "session_id": "s-p08", "elapsed_s": 1.0, "attempts": ()}

    async def no_citations(answer):
        return {"total": 0, "verified": 0, "missing": [], "unreachable": []}

    async def no_repair(user_message, answer, report):
        return ""

    monkeypatch.setattr(dsh_bridge, "run_assistant_stream", fake_stream)
    monkeypatch.setattr(ai_api, "_done_citation_fields", no_citations)
    monkeypatch.setattr(ai_api, "_repair_answer_once", no_repair)

    # 输入不能用「你好」：寒暄会命中极简快轨（不走 DSH 假流式桩），测不到本用例要验的接线
    body = await _run_stream_body({
        "messages": [{"role": "user", "content": "帮我分析一下这段设定的伏笔是否合理"}],
        "session_id": "chat-p08-block",
    })

    assert '"type": "quality_gate"' in body
    assert '"allow_commit": false' in body
    assert '"commit_action": "block"' in body
    assert '"mode": "enforce"' in body


@pytest.mark.asyncio
async def test_DSH流式_正常回答允许提交(tmp_path, monkeypatch):
    from app.api import ai as ai_api
    from app.core import dsh_bridge

    monkeypatch.setenv(dsh_bridge.DSH_SESSION_STORE_ENV, str(tmp_path / "s.json"))

    async def fake_stream(prompt, **kwargs):
        yield {"type": "content", "content": "你好！我可以帮你整理设定、检查伏笔和续写章节。"}
        yield {"type": "done", "engine": "dsh", "session_id": "s-p08-ok", "elapsed_s": 1.0, "attempts": ()}

    async def no_citations(answer):
        return {"total": 0, "verified": 0, "missing": [], "unreachable": []}

    monkeypatch.setattr(dsh_bridge, "run_assistant_stream", fake_stream)
    monkeypatch.setattr(ai_api, "_done_citation_fields", no_citations)

    # 同上：避开寒暄快轨，确保走 DSH 假流式桩，质量门禁才会以 enforce 模式下发
    body = await _run_stream_body({
        "messages": [{"role": "user", "content": "帮我分析一下这段设定的伏笔是否合理"}],
        "session_id": "chat-p08-ok",
    })

    assert '"type": "quality_gate"' in body
    assert '"allow_commit": true' in body
    assert '"mode": "enforce"' in body


@pytest.mark.asyncio
async def test_DSH非流式_正常回答允许提交(tmp_path, monkeypatch):
    from unittest.mock import MagicMock
    from app.api import ai as ai_api
    from app.core import dsh_bridge

    monkeypatch.setenv(dsh_bridge.DSH_SESSION_STORE_ENV, str(tmp_path / "s.json"))

    mock_res = MagicMock()
    mock_res.ok = True
    mock_res.status = dsh_bridge.STATUS_OK
    mock_res.text = "你好！我可以帮你整理设定、检查伏笔和续写章节。"
    mock_res.elapsed_s = 0.5
    mock_res.capabilities = {}

    async def fake_task(prompt, **kwargs):
        return mock_res

    async def no_citations(answer):
        return {"total": 0, "verified": 0, "missing": [], "unreachable": []}

    monkeypatch.setattr(dsh_bridge, "run_assistant_task", fake_task)
    monkeypatch.setattr(ai_api, "_done_citation_fields", no_citations)

    res = await ai_api._ai_chat_core({
        "messages": [{"role": "user", "content": "你好"}],
        "session_id": "chat-p08-nonstream-ok",
    })

    assert res["code"] == 0
    data = res["data"]
    assert data["response"] == "你好！我可以帮你整理设定、检查伏笔和续写章节。"
    assert data["quality_gate"]["allow_commit"] is True
    assert data["quality_gate"]["mode"] == "enforce"


@pytest.mark.asyncio
async def test_DSH非流式_命中阻断置空(tmp_path, monkeypatch):
    from unittest.mock import MagicMock
    from app.api import ai as ai_api
    from app.core import dsh_bridge

    monkeypatch.setenv(dsh_bridge.DSH_SESSION_STORE_ENV, str(tmp_path / "s.json"))

    mock_res = MagicMock()
    mock_res.ok = True
    mock_res.status = dsh_bridge.STATUS_OK
    mock_res.text = "详情见 https://example.com/fake 这个虚假链接。"
    mock_res.elapsed_s = 0.5
    mock_res.capabilities = {}

    async def fake_task(prompt, **kwargs):
        return mock_res

    async def no_citations(answer):
        return {"total": 0, "verified": 0, "missing": [], "unreachable": []}

    async def no_repair(user_message, answer, report):
        return ""

    monkeypatch.setattr(dsh_bridge, "run_assistant_task", fake_task)
    monkeypatch.setattr(ai_api, "_done_citation_fields", no_citations)
    monkeypatch.setattr(ai_api, "_repair_answer_once", no_repair)

    res = await ai_api._ai_chat_core({
        "messages": [{"role": "user", "content": "你好"}],
        "session_id": "chat-p08-nonstream-block",
    })

    assert res["code"] == 0
    data = res["data"]
    # 命中严重阻断且修复失败，提交回答必须被置空
    assert data["response"] == ""
    assert data["quality_gate"]["allow_commit"] is False
    assert data["quality_gate"]["commit_action"] == "block"
    assert data["quality_gate"]["mode"] == "enforce"


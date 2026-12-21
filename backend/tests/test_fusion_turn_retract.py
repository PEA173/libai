"""熔炼轮内拼接修复契约：续轮前整轮撤回 + 通读门禁会话免检。

ai.py 流式主臂难以单测直驱，这里断言源码契约 + 回放模拟前端累计逻辑：
content 逐片 append、text_retract{scope:turn} 清空，最终只剩第二遍（单遍）。
"""
from __future__ import annotations

import pathlib

AI_PY = pathlib.Path(__file__).resolve().parents[1] / "app" / "api" / "ai.py"
SRC = AI_PY.read_text(encoding="utf-8")


def test_read_and_quality_retry_emit_turn_retract_and_clear_parts():
    assert SRC.count('emit("text_retract", {"scope": "turn"') == 3
    assert '"reason": "fusion_read_retry"' in SRC
    assert '"reason": "fusion_quality_retry"' in SRC
    # 质检续轮不再拼分隔线
    assert "中性分隔，不把内部质检流程名露给用户" not in SRC


def test_read_gate_session_exemption():
    # accept1 修复：免检改落库覆盖账（重启不丢），不再用进程内 set
    assert "coverage_missing" in SRC
    assert "record_read_result" in SRC
    assert "_fusion_read_retries < 3" in SRC


def test_ask_retry_keeps_completed_body():
    # 拍板续轮正文已齐、只补提问：不得整轮撤回（会删掉完整方案）
    ask_block = SRC.split('"phase": "fusion_ask_retry"')[1][:400]
    assert "text_retract" not in ask_block


def _replay(events):
    buf = ""
    for e in events:
        if e["type"] == "content":
            buf += e["content"]
        elif e["type"] == "text_retract" and e.get("scope") == "turn":
            buf = ""
    return buf


def test_replay_single_pass_after_retract():
    events = [
        {"type": "content", "content": "第一遍方向判断"},
        {"type": "status", "phase": "fusion_read_retry"},
        {"type": "text_retract", "scope": "turn"},
        {"type": "content", "content": "第二遍方向判断"},
    ]
    assert _replay(events) == "第二遍方向判断"


def test_quality_supplement_and_degraded_wiring():
    # 复测A：扩写缺项只补缺项（保留正文+接缝）、续轮上限2、
    # 耗尽降级明示+撤卡+quality_issues落库+done degraded
    assert "_fusion_retry_count < 2" in SRC
    assert "build_fusion_supplement_prompt" in SRC
    assert "【质检补齐】" in SRC
    assert "build_fusion_degraded_notice" in SRC
    assert "false_readthrough_issues" in SRC
    assert '"degraded": True' in SRC
    assert "quality_issues=_fusion_issues" in SRC

"""
Answer Quality - Gate Trace Plan Tests（trace 审计语义证明）

冻结语义：
- FAIL → 无 ANSWER_COMMITTED；FINAL_GATE_COMPLETED(status=BLOCKED) + ANSWER_BLOCKED；
- PASS / PARTIAL → ANSWER_COMMITTED（PARTIAL 附声明提交，仍记已提交）；
- 未知决策按 PASS 路径降级（与门禁异常降级一致）。
"""
from app.services.answer_quality.service import plan_gate_trace_events


def _types(plan):
    return [p["event_type"] for p in plan]


class TestGateTracePlan:
    def test_fail_has_no_answer_committed(self):
        plan = plan_gate_trace_events("FAIL", "abc123")
        assert "ANSWER_COMMITTED" not in _types(plan)

    def test_fail_emits_answer_blocked(self):
        plan = plan_gate_trace_events("FAIL", "abc123")
        assert "ANSWER_BLOCKED" in _types(plan)
        blocked = next(p for p in plan if p["event_type"] == "ANSWER_BLOCKED")
        assert blocked["metadata"]["answer_hash"] == "abc123"
        assert blocked["complete_status"] == "BLOCKED"

    def test_fail_gate_completed_status_blocked(self):
        plan = plan_gate_trace_events("FAIL")
        gate = next(p for p in plan if p["event_type"] == "FINAL_GATE_COMPLETED")
        assert gate["complete_status"] == "BLOCKED"
        assert gate["metadata"]["decision"] == "FAIL"

    def test_pass_emits_answer_committed(self):
        plan = plan_gate_trace_events("PASS", "abc123")
        assert "ANSWER_COMMITTED" in _types(plan)
        assert "ANSWER_BLOCKED" not in _types(plan)
        committed = next(p for p in plan if p["event_type"] == "ANSWER_COMMITTED")
        assert committed["metadata"]["answer_hash"] == "abc123"

    def test_partial_still_committed(self):
        plan = plan_gate_trace_events("PARTIAL", "abc123")
        assert "ANSWER_COMMITTED" in _types(plan)
        assert "ANSWER_BLOCKED" not in _types(plan)

    def test_unknown_decision_degrades_to_pass_path(self):
        plan = plan_gate_trace_events("SOMETHING_ELSE")
        assert "ANSWER_COMMITTED" in _types(plan)
        assert "ANSWER_BLOCKED" not in _types(plan)

# backend/tests/test_flow_state_detector.py
"""P2-1: FlowStateDetector 单元测试"""
from app.core.flow_state_detector import (
    FlowStateInput,
    FlowStateAssessment,
    FlowStateDetector,
)


class TestFlowStateInput:
    """Pydantic 模型校验测试"""

    def test_valid_input(self):
        inp = FlowStateInput(
            flow_index=0.85,
            blocker_index=0.1,
            typing_speed=4.5,
            pause_duration=2000,
        )
        assert inp.flow_index == 0.85
        assert inp.blocker_index == 0.1

    def test_flow_index_clamped_to_range(self):
        """flow_index 超出 [0.0, 1.0] 时自动 clamp"""
        inp = FlowStateInput(flow_index=1.5, blocker_index=0.0, typing_speed=0, pause_duration=0)
        assert inp.flow_index == 1.0

        inp2 = FlowStateInput(flow_index=-0.5, blocker_index=0.0, typing_speed=0, pause_duration=0)
        assert inp2.flow_index == 0.0

    def test_blocker_index_clamped_to_range(self):
        inp = FlowStateInput(flow_index=0.0, blocker_index=2.0, typing_speed=0, pause_duration=0)
        assert inp.blocker_index == 1.0


class TestFlowStateDetectorDetect:
    """detect() 阈值判定测试"""

    def test_high_flow_low_blocker_returns_flow_state(self):
        """flow_index >= 0.8 → state='flow', should_assist=False"""
        inp = FlowStateInput(flow_index=0.85, blocker_index=0.1, typing_speed=4.5, pause_duration=2000)
        result = FlowStateDetector.detect(inp)
        assert result.state == "flow"
        assert result.should_assist is False
        assert result.intention == ""

    def test_high_blocker_returns_blocker_state(self):
        """blocker_index >= 0.7 → state='blocker', should_assist=True"""
        inp = FlowStateInput(flow_index=0.2, blocker_index=0.75, typing_speed=0.5, pause_duration=50000)
        result = FlowStateDetector.detect(inp)
        assert result.state == "blocker"
        assert result.should_assist is True
        assert "提示建议" in result.intention

    def test_neutral_state(self):
        """中间值 → state='neutral', should_assist=False"""
        inp = FlowStateInput(flow_index=0.5, blocker_index=0.4, typing_speed=2.0, pause_duration=10000)
        result = FlowStateDetector.detect(inp)
        assert result.state == "neutral"
        assert result.should_assist is False

    def test_flow_takes_priority_over_blocker(self):
        """当 flow_index >= 0.8 且 blocker_index >= 0.7 时，优先判定为 flow（不干扰创作者）"""
        inp = FlowStateInput(flow_index=0.85, blocker_index=0.75, typing_speed=4.0, pause_duration=50000)
        result = FlowStateDetector.detect(inp)
        assert result.state == "flow"
        assert result.should_assist is False

    def test_boundary_flow_index_exact_08(self):
        """flow_index 恰好 0.8 → flow"""
        inp = FlowStateInput(flow_index=0.8, blocker_index=0.3, typing_speed=3.5, pause_duration=5000)
        result = FlowStateDetector.detect(inp)
        assert result.state == "flow"

    def test_boundary_blocker_index_exact_07(self):
        """blocker_index 恰好 0.7 → blocker"""
        inp = FlowStateInput(flow_index=0.3, blocker_index=0.7, typing_speed=0.8, pause_duration=46000)
        result = FlowStateDetector.detect(inp)
        assert result.state == "blocker"
        assert result.should_assist is True

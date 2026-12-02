# backend/tests/test_flow_integration.py
"""P2-3: 心流数据全链路集成测试"""
from app.core.flow_state_detector import FlowStateInput, FlowStateDetector
from app.core.frontend_state_cache import frontend_state_cache


class TestFlowStateCacheIntegration:
    """心流数据缓存集成测试"""

    def setup_method(self):
        """每个测试前清理全局单例状态"""
        from app.core.frontend_state_cache import frontend_state_cache
        frontend_state_cache._flow_state.clear()
        frontend_state_cache._current_page_state.clear()

    def test_update_flow_state_stores_in_cache(self):
        """update_flow_state 后数据可在 _flow_state 中读取"""
        frontend_state_cache.update_flow_state(
            flow_index=0.85,
            blocker_index=0.1,
            typing_speed=4.5,
            pause_duration=2000,
        )
        assert frontend_state_cache._flow_state.get("flow_index") == 0.85
        assert frontend_state_cache._flow_state.get("blocker_index") == 0.1
        assert frontend_state_cache._flow_state.get("typing_speed") == 4.5
        assert frontend_state_cache._flow_state.get("pause_duration") == 2000

    def test_update_flow_state_defaults(self):
        """不传参数时默认值为 0"""
        frontend_state_cache.update_flow_state()
        assert frontend_state_cache._flow_state.get("flow_index") == 0.0
        assert frontend_state_cache._flow_state.get("blocker_index") == 0.0
        assert frontend_state_cache._flow_state.get("typing_speed") == 0.0
        assert frontend_state_cache._flow_state.get("pause_duration") == 0


class TestFlowDetectorToCachePipeline:
    """FlowStateDetector → frontend_state_cache 管道测试"""

    def setup_method(self):
        """每个测试前清理全局单例状态"""
        from app.core.frontend_state_cache import frontend_state_cache
        frontend_state_cache._flow_state.clear()
        frontend_state_cache._current_page_state.clear()

    def test_blocker_state_detected_from_cache_data(self):
        """从缓存数据中检测到阻碍态"""
        frontend_state_cache.update_flow_state(
            flow_index=0.2,
            blocker_index=0.75,
            typing_speed=0.5,
            pause_duration=50000,
        )
        flow_index = frontend_state_cache._flow_state.get("flow_index", 0.0)
        blocker_index = frontend_state_cache._flow_state.get("blocker_index", 0.0)

        assessment = FlowStateDetector.detect(
            FlowStateInput(
                flow_index=flow_index,
                blocker_index=blocker_index,
                typing_speed=frontend_state_cache._flow_state.get("typing_speed", 0.0),
                pause_duration=frontend_state_cache._flow_state.get("pause_duration", 0),
            )
        )
        assert assessment.state == "blocker"
        assert assessment.should_assist is True

    def test_flow_state_detected_from_cache_data(self):
        """从缓存数据中检测到心流态"""
        frontend_state_cache.update_flow_state(
            flow_index=0.9,
            blocker_index=0.1,
            typing_speed=5.0,
            pause_duration=1000,
        )
        flow_index = frontend_state_cache._flow_state.get("flow_index", 0.0)
        blocker_index = frontend_state_cache._flow_state.get("blocker_index", 0.0)

        assessment = FlowStateDetector.detect(
            FlowStateInput(
                flow_index=flow_index,
                blocker_index=blocker_index,
                typing_speed=frontend_state_cache._flow_state.get("typing_speed", 0.0),
                pause_duration=frontend_state_cache._flow_state.get("pause_duration", 0),
            )
        )
        assert assessment.state == "flow"
        assert assessment.should_assist is False

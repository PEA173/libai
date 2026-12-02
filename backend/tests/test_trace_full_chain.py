"""
Unit tests for trace protocol consistency and lifecycle duration:
1. TraceEvent.to_dict() outputs "type": "assistant_trace"
2. Event duration calculated factually (no 0ms hardcoded placeholders)
3. TraceEventBus complete() calculates actual duration_ms
"""

import time
import pytest

from app.services.trace_event_bus import TraceEvent, TraceEventBus, TraceEventType


def test_trace_event_dict_has_type_assistant_trace():
    """TraceEvent.to_dict() must include type='assistant_trace' for frontend SSE parser discrimination."""
    ev = TraceEvent(
        trace_id="tr-test-1",
        request_id="req-test-1",
        generation_id="gen-test-1",
        event_id="ev-test-1",
        seq=1,
        timestamp=time.time(),
        event_type=TraceEventType.REQUEST_RECEIVED,
        stage="START",
        status="RUNNING",
        summary="测试请求",
        metadata={"user_input": "你好"},
    )
    d = ev.to_dict()
    assert d.get("type") == "assistant_trace"
    assert d.get("trace_id") == "tr-test-1"
    assert d.get("event_type") == "REQUEST_RECEIVED"


def test_trace_bus_completion_calculates_real_duration():
    """TraceEventBus complete() must calculate actual duration_ms > 0 and emit final COMPLETED event."""
    bus = TraceEventBus(request_id="req-1", generation_id="gen-1", trace_id="tr-dur-1")
    ev = bus.emit(TraceEventType.REQUEST_RECEIVED, "请求接收", status="RUNNING")
    time.sleep(0.05)  # 50ms to exceed Windows 15.6ms clock tick
    final_ev = bus.complete(ev)
    assert final_ev is not None
    assert final_ev.status == "COMPLETED"
    assert final_ev.duration_ms is not None
    assert final_ev.duration_ms >= 20.0
    d = final_ev.to_dict()
    assert d["duration_ms"] >= 20.0
    assert d["type"] == "assistant_trace"


def test_trace_step_id_lifecycle_and_parallel_isolation():
    """Verify that logical step_id is preserved on completion while event_id is distinct, and concurrent steps with same stage do not collide."""
    bus = TraceEventBus(request_id="req-iso", generation_id="gen-iso", trace_id="tr-iso")

    # Two concurrent steps in the exact same stage / event_type
    step1_running = bus.emit(
        event_type=TraceEventType.TOOL_DECISION_STARTED,
        summary="步骤 1: 角色设计",
        stage="TOOL_DECISION",
        step_id="step-uuid-1",
    )
    step2_running = bus.emit(
        event_type=TraceEventType.TOOL_DECISION_STARTED,
        summary="步骤 2: 世界观检索",
        stage="TOOL_DECISION",
        step_id="step-uuid-2",
    )

    # Distinct step_ids and event_ids
    assert step1_running.step_id == "step-uuid-1"
    assert step2_running.step_id == "step-uuid-2"
    assert step1_running.event_id != step2_running.event_id

    # Step 1 completes with duration
    time.sleep(0.03)
    step1_completed = bus.complete(step1_running, status="COMPLETED")

    assert step1_completed.step_id == "step-uuid-1"
    # Event ID is new (discrete completion event), but step_id points to same logical step
    assert step1_completed.event_id != step1_running.event_id
    assert step1_completed.status == "COMPLETED"
    assert step1_completed.duration_ms is not None and step1_completed.duration_ms > 0

    # Step 2 is completed as FAILED independently
    step2_failed = bus.complete(step2_running, status="FAILED")
    assert step2_failed.step_id == "step-uuid-2"
    assert step2_failed.status == "FAILED"

    # Verify serialization
    d1 = step1_completed.to_dict()
    d2 = step2_failed.to_dict()
    assert d1["step_id"] == "step-uuid-1"
    assert d2["step_id"] == "step-uuid-2"
    assert d1["status"] == "COMPLETED"
    assert d2["status"] == "FAILED"


def test_trace_parent_and_parallel_group_correlation():
    """Verify that parent_step_id and parallel_group_id are transmitted faithfully."""
    bus = TraceEventBus(request_id="req-grp", generation_id="gen-grp", trace_id="tr-grp")
    ev = bus.emit(
        event_type=TraceEventType.QUERY_STARTED,
        summary="并发查询分片",
        parent_step_id="parent-step-99",
        parallel_group_id="grp-batch-1",
    )
    d = ev.to_dict()
    assert d["parent_step_id"] == "parent-step-99"
    assert d["parallel_group_id"] == "grp-batch-1"
    assert d["step_id"] == ev.event_id  # Auto-generated when omitted


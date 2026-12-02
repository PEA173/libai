"""
Trace Event Tests - Validate Trace Event Bus functionality
"""
import pytest
import asyncio
import time
from unittest.mock import AsyncMock, MagicMock

# Import the trace event bus
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))

from app.services.trace_event_bus import (
    TraceEventBus, TraceEventType, TraceStatus, 
    get_trace_bus, register_trace_bus, unregister_trace_bus
)


class TestTraceEventBus:
    """Test Trace Event Bus core functionality."""
    
    def test_create_bus(self):
        """Test creating a trace bus."""
        bus = TraceEventBus("req-1", "gen-1")
        assert bus.request_id == "req-1"
        assert bus.generation_id == "gen-1"
        assert bus.trace_id is not None
        assert bus.last_seq == 0
    
    def test_emit_event(self):
        """Test emitting a trace event."""
        bus = TraceEventBus("req-1", "gen-1")
        event = bus.emit(
            event_type=TraceEventType.REQUEST_RECEIVED,
            summary="Request received",
            stage="request",
        )
        
        assert event.trace_id == bus.trace_id
        assert event.request_id == "req-1"
        assert event.generation_id == "gen-1"
        assert event.seq == 1
        assert event.event_type == TraceEventType.REQUEST_RECEIVED
        assert event.status == "RUNNING"
        assert event.started_at is not None
    
    def test_complete_event(self):
        """Test completing a trace event."""
        bus = TraceEventBus("req-1", "gen-1")
        event = bus.emit(
            event_type=TraceEventType.QUERY_STARTED,
            summary="Starting query",
            stage="research",
        )

        time.sleep(0.01)  # Small delay
        completed_event = bus.complete(event, status="COMPLETED", duration_ms=10.5)

        # Original event should remain RUNNING
        assert event.status == "RUNNING"
        # New completed event should have COMPLETED status
        assert completed_event is not None
        assert completed_event.status == "COMPLETED"
        assert completed_event.duration_ms == 10.5
        assert completed_event.completed_at is not None
    
    def test_seq_increment(self):
        """Test sequence numbering."""
        bus = TraceEventBus("req-1", "gen-1")
        e1 = bus.emit(TraceEventType.REQUEST_RECEIVED, "First")
        e2 = bus.emit(TraceEventType.REQUEST_UNDERSTOOD, "Second")
        e3 = bus.emit(TraceEventType.PLAN_CREATED, "Third")
        
        assert e1.seq == 1
        assert e2.seq == 2
        assert e3.seq == 3
        assert bus.last_seq == 3
    
    def test_parallel_groups(self):
        """Test parallel group tracking."""
        bus = TraceEventBus("req-1", "gen-1")
        e1 = bus.emit(
            TraceEventType.QUERY_STARTED, "Query A",
            parallel_group_id="parallel-1"
        )
        e2 = bus.emit(
            TraceEventType.QUERY_STARTED, "Query B",
            parallel_group_id="parallel-1"
        )
        e3 = bus.emit(
            TraceEventType.QUERY_STARTED, "Query C",
            parallel_group_id="parallel-2"
        )
        
        assert e1.parallel_group_id == "parallel-1"
        assert e2.parallel_group_id == "parallel-1"
        assert e3.parallel_group_id == "parallel-2"
    
    def test_parent_step(self):
        """Test parent step tracking."""
        bus = TraceEventBus("req-1", "gen-1")
        parent = bus.emit(TraceEventType.RESEARCH_STARTED, "Research started")
        child = bus.emit(
            TraceEventType.QUERY_STARTED, "Query started",
            parent_step_id=parent.event_id
        )
        
        assert child.parent_step_id == parent.event_id
    
    def test_to_dict(self):
        """Test event serialization."""
        bus = TraceEventBus("req-1", "gen-1")
        event = bus.emit(TraceEventType.REQUEST_RECEIVED, "Test")
        d = event.to_dict()
        
        assert "trace_id" in d
        assert "request_id" in d
        assert "generation_id" in d
        assert "event_id" in d
        assert "seq" in d
        assert "timestamp" in d
        assert "event_type" in d
        assert "stage" in d
        assert "status" in d
        assert "summary" in d
        assert "metadata" in d
    
    def test_to_sse_event(self):
        """Test SSE serialization."""
        bus = TraceEventBus("req-1", "gen-1")
        event = bus.emit(TraceEventType.REQUEST_RECEIVED, "Test")
        sse = event.to_sse_event()
        
        assert sse.startswith("event: assistant_trace")
        assert "data:" in sse
        assert "REQUEST_RECEIVED" in sse
    
    def test_replay_events(self):
        """Test replay buffer."""
        bus = TraceEventBus("req-1", "gen-1")
        bus.emit(TraceEventType.REQUEST_RECEIVED, "First")
        bus.emit(TraceEventType.QUERY_STARTED, "Second")
        bus.emit(TraceEventType.QUERY_COMPLETED, "Third")
        
        # Replay from seq 1 should get events 2 and 3
        replay = bus.get_replay_events(from_seq=1)
        assert len(replay) == 2
        assert replay[0].seq == 2
        assert replay[1].seq == 3
        
        # Replay from seq 0 should get all
        all_events = bus.get_replay_events(from_seq=0)
        assert len(all_events) == 3


class TestTraceBusRegistry:
    """Test global trace bus registry."""
    
    def setup_method(self):
        """Clear registry before each test."""
        from app.services.trace_event_bus import _trace_buses
        _trace_buses.clear()
    
    def test_register_and_get(self):
        """Test registering and retrieving trace buses."""
        bus = TraceEventBus("req-1", "gen-1")
        register_trace_bus("req-1", bus)
        
        assert get_trace_bus("req-1") is bus
    
    def test_unregister(self):
        """Test unregistering trace buses."""
        bus = TraceEventBus("req-1", "gen-1")
        register_trace_bus("req-1", bus)
        unregister_trace_bus("req-1")
        
        assert get_trace_bus("req-1") is None
    
    def test_get_nonexistent(self):
        """Test getting non-existent bus."""
        assert get_trace_bus("nonexistent") is None


class TestTraceEventTypes:
    """Test all trace event types are defined."""
    
    def test_p0_events(self):
        """Test P0 critical events."""
        assert hasattr(TraceEventType, 'REQUEST_RECEIVED')
        assert hasattr(TraceEventType, 'REQUEST_UNDERSTOOD')
        assert hasattr(TraceEventType, 'CONSTRAINTS_LOCKED')
        assert hasattr(TraceEventType, 'PLAN_CREATED')
        assert hasattr(TraceEventType, 'TOOL_DECISION_STARTED')
        assert hasattr(TraceEventType, 'TOOL_DECISION_COMPLETED')
        assert hasattr(TraceEventType, 'RESEARCH_STARTED')
        assert hasattr(TraceEventType, 'QUERY_STARTED')
        assert hasattr(TraceEventType, 'QUERY_COMPLETED')
        assert hasattr(TraceEventType, 'CANDIDATE_FILTER_STARTED')
        assert hasattr(TraceEventType, 'CANDIDATE_FILTER_COMPLETED')
        assert hasattr(TraceEventType, 'EVIDENCE_STARTED')
        assert hasattr(TraceEventType, 'EVIDENCE_COMPLETED')
        assert hasattr(TraceEventType, 'SYNTHESIS_STARTED')
        assert hasattr(TraceEventType, 'SYNTHESIS_COMPLETED')
        assert hasattr(TraceEventType, 'QUALITY_GATE_STARTED')
        assert hasattr(TraceEventType, 'QUALITY_GATE_FAILED')
        assert hasattr(TraceEventType, 'QUALITY_GATE_PASSED')
        assert hasattr(TraceEventType, 'REPAIR_STARTED')
        assert hasattr(TraceEventType, 'REPAIR_COMPLETED')
        assert hasattr(TraceEventType, 'FINAL_GATE_STARTED')
        assert hasattr(TraceEventType, 'FINAL_GATE_COMPLETED')
        assert hasattr(TraceEventType, 'ANSWER_COMMITTED')
        assert hasattr(TraceEventType, 'REQUEST_FAILED')
        assert hasattr(TraceEventType, 'REQUEST_CANCELLED')
        assert hasattr(TraceEventType, 'REQUEST_SUPERSEDED')
    
    def test_cache_events(self):
        """Test cache events."""
        assert hasattr(TraceEventType, 'CACHE_HIT')
        assert hasattr(TraceEventType, 'CACHE_VALID')
        assert hasattr(TraceEventType, 'CACHE_STALE')
        assert hasattr(TraceEventType, 'CACHE_REVALIDATED')
    
    def test_result_events(self):
        """Test result events."""
        assert hasattr(TraceEventType, 'QUERY_RESULT')
        assert hasattr(TraceEventType, 'CANDIDATE_RESULT')
        assert hasattr(TraceEventType, 'EVIDENCE_RESULT')
        assert hasattr(TraceEventType, 'QUALITY_RESULT')


class TestTraceBusCancelSupersede:
    """Test cancel and supersede functionality."""
    
    def test_cancel(self):
        """Test marking bus as cancelled."""
        bus = TraceEventBus("req-1", "gen-1")
        assert not bus.is_cancelled
        bus.mark_cancelled()
        assert bus.is_cancelled
    
    def test_supersede(self):
        """Test marking bus as superseded."""
        bus = TraceEventBus("req-1", "gen-1")
        assert not bus.is_superseded
        bus.mark_superseded("gen-2")
        assert bus.is_superseded
        assert bus.superseded_by == "gen-2"
    
    def test_supersede_preserves_original(self):
        """Test that superseded bus keeps original generation_id."""
        bus = TraceEventBus("req-1", "gen-1")
        bus.mark_superseded("gen-2")
        assert bus.generation_id == "gen-1"
        assert bus.superseded_by == "gen-2"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])

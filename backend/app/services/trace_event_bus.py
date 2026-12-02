"""
Trace Event Bus - Real-time trace event system for Global AI Assistant V2

Runtime Actions -> Trace Events -> SSE -> UI
"""
from __future__ import annotations
import asyncio
import logging
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional
import json

logger = logging.getLogger(__name__)


class TraceEventType(str, Enum):
    """Trace event types matching spec Section 8."""
    # P0: Critical lifecycle
    REQUEST_RECEIVED = "REQUEST_RECEIVED"
    REQUEST_UNDERSTOOD = "REQUEST_UNDERSTOOD"
    CONSTRAINTS_LOCKED = "CONSTRAINTS_LOCKED"
    PLAN_CREATED = "PLAN_CREATED"
    
    TOOL_DECISION_STARTED = "TOOL_DECISION_STARTED"
    TOOL_DECISION_COMPLETED = "TOOL_DECISION_COMPLETED"
    
    RESEARCH_STARTED = "RESEARCH_STARTED"
    QUERY_STARTED = "QUERY_STARTED"
    QUERY_COMPLETED = "QUERY_COMPLETED"
    # GPT-like 自主研究扩展（加法，不破坏现有链路）
    INTENT_UNDERSTOOD = "INTENT_UNDERSTOOD"
    PAGE_FETCH_STARTED = "PAGE_FETCH_STARTED"
    PAGE_FETCH_COMPLETED = "PAGE_FETCH_COMPLETED"
    EVIDENCE_VERIFYING = "EVIDENCE_VERIFYING"
    GAP_DETECTED = "GAP_DETECTED"
    RESEARCH_ROUND_STARTED = "RESEARCH_ROUND_STARTED"
    RESEARCH_ROUND_COMPLETED = "RESEARCH_ROUND_COMPLETED"
    RESEARCH_COMPLETED = "RESEARCH_COMPLETED"
    
    CANDIDATE_FILTER_STARTED = "CANDIDATE_FILTER_STARTED"
    CANDIDATE_FILTER_COMPLETED = "CANDIDATE_FILTER_COMPLETED"
    
    EVIDENCE_STARTED = "EVIDENCE_STARTED"
    EVIDENCE_COMPLETED = "EVIDENCE_COMPLETED"
    
    SYNTHESIS_STARTED = "SYNTHESIS_STARTED"
    SYNTHESIS_COMPLETED = "SYNTHESIS_COMPLETED"
    
    QUALITY_GATE_STARTED = "QUALITY_GATE_STARTED"
    QUALITY_GATE_FAILED = "QUALITY_GATE_FAILED"
    QUALITY_GATE_PASSED = "QUALITY_GATE_PASSED"
    
    REPAIR_STARTED = "REPAIR_STARTED"
    REPAIR_COMPLETED = "REPAIR_COMPLETED"
    
    FINAL_GATE_STARTED = "FINAL_GATE_STARTED"
    FINAL_GATE_COMPLETED = "FINAL_GATE_COMPLETED"
    
    ANSWER_COMMITTED = "ANSWER_COMMITTED"
    # Answer Integrity V1：门禁 FAIL 时错误原文不得提交，以该事件替代 ANSWER_COMMITTED
    ANSWER_BLOCKED = "ANSWER_BLOCKED"
    REQUEST_FAILED = "REQUEST_FAILED"
    REQUEST_CANCELLED = "REQUEST_CANCELLED"
    REQUEST_SUPERSEDED = "REQUEST_SUPERSEDED"
    
    # Cache & Retry
    CACHE_HIT = "CACHE_HIT"
    CACHE_VALID = "CACHE_VALID"
    CACHE_STALE = "CACHE_STALE"
    CACHE_REVALIDATED = "CACHE_REVALIDATED"
    
    # P1: Key results
    QUERY_RESULT = "QUERY_RESULT"
    CANDIDATE_RESULT = "CANDIDATE_RESULT"
    EVIDENCE_RESULT = "EVIDENCE_RESULT"
    QUALITY_RESULT = "QUALITY_RESULT"
    
    # P2: Fine-grained progress
    PROGRESS = "PROGRESS"


class TraceStatus(str, Enum):
    """Trace event status matching spec Section 17."""
    PLANNED = "PLANNED"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    # Answer Integrity V1：Final Gate 阻断态（FAIL 时错误答案被阻止提交）
    BLOCKED = "BLOCKED"
    CACHED = "CACHED"
    SKIPPED = "SKIPPED"
    CANCELLED = "CANCELLED"
    SUPERSEDED = "SUPERSEDED"


@dataclass
class TraceEvent:
    """
    Trace event data structure matching spec Section 9.
    Each event represents a Runtime Action.
    """
    trace_id: str
    request_id: str
    generation_id: str
    event_id: str
    seq: int
    timestamp: float
    event_type: str
    stage: str
    status: str
    summary: str
    metadata: Dict[str, Any]
    started_at: Optional[float] = None
    completed_at: Optional[float] = None
    duration_ms: Optional[float] = None
    attempt: int = 1
    parent_step_id: Optional[str] = None
    parallel_group_id: Optional[str] = None
    step_id: Optional[str] = None
    
    def to_dict(self) -> Dict[str, Any]:
        """Serialize to dict for SSE transmission."""
        return {
            "type": "assistant_trace",
            "trace_id": self.trace_id,
            "request_id": self.request_id,
            "generation_id": self.generation_id,
            "event_id": self.event_id,
            "step_id": self.step_id or self.event_id,
            "seq": self.seq,
            "timestamp": self.timestamp,
            "event_type": self.event_type,
            "stage": self.stage,
            "status": self.status,
            "summary": self.summary,
            "metadata": self.metadata,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "duration_ms": self.duration_ms,
            "attempt": self.attempt,
            "parent_step_id": self.parent_step_id,
            "parallel_group_id": self.parallel_group_id,
        }
    
    def to_sse_event(self, event_name: str = "assistant_trace") -> str:
        """Convert to SSE format."""
        data = json.dumps(self.to_dict(), ensure_ascii=False)
        return f"event: {event_name}\ndata: {data}\n\n"


class TraceEventBus:
    """
    Trace Event Bus - Unified queue for ordered SSE output.
    Spec Section 13: Parallel workers must not write SSE directly.
    """
    
    def __init__(self, request_id: str, generation_id: str, trace_id: Optional[str] = None):
        self.request_id = request_id
        self.generation_id = generation_id
        self.trace_id = trace_id or str(uuid.uuid4())
        self._queue: asyncio.Queue = asyncio.Queue()
        self._seq = 0
        self._start_time = time.monotonic()
        self._runtime_started_at = time.time()
        self._events: List[TraceEvent] = []
        self._buffer_size = 50  # Recent events for replay
        self._cancelled = False
        self._superseded = False
        self._superseded_by = None
    
    def emit(self, event_type: str, summary: str, metadata: Optional[Dict[str, Any]] = None,
             status: str = "RUNNING", stage: str = "", parent_step_id: Optional[str] = None,
             parallel_group_id: Optional[str] = None, step_id: Optional[str] = None) -> TraceEvent:
        """
        Emit a trace event. MUST be called BEFORE action starts for STARTED events.
        Spec Section 10: STARTED events must be flushed immediately.
        """
        self._seq += 1
        now = time.monotonic()
        evt_id = str(uuid.uuid4())
        event = TraceEvent(
            trace_id=self.trace_id,
            request_id=self.request_id,
            generation_id=self.generation_id,
            event_id=evt_id,
            seq=self._seq,
            timestamp=now,
            event_type=event_type,
            stage=stage or event_type,
            status=status,
            summary=summary,
            metadata=metadata or {},
            started_at=now,
            parent_step_id=parent_step_id,
            parallel_group_id=parallel_group_id,
            step_id=step_id or evt_id,
        )
        self._events.append(event)
        # Keep only recent events in memory
        if len(self._events) > 200:
            self._events = self._events[-100:]
        return event
    
    def complete(self, event: TraceEvent, status: str = "COMPLETED", 
                 duration_ms: Optional[float] = None, metadata: Optional[Dict[str, Any]] = None):
        """Mark an event as completed. Returns a new completed event."""
        if event is None:
            return None
        # Create a new completed event to avoid yielding the same object twice
        new_event = TraceEvent(
            trace_id=event.trace_id,
            request_id=event.request_id,
            generation_id=event.generation_id,
            event_id=str(uuid.uuid4()),
            seq=event.seq + 0.5,  # Same seq but slightly different to indicate completion
            timestamp=time.monotonic(),
            event_type=event.event_type,
            stage=event.stage,
            status=status,
            summary=event.summary,
            metadata=metadata or event.metadata.copy() if metadata else event.metadata.copy(),
            started_at=event.started_at,
            completed_at=time.monotonic(),
            duration_ms=duration_ms if duration_ms is not None else (time.monotonic() - (event.started_at or time.monotonic())) * 1000,
            attempt=event.attempt,
            parent_step_id=event.parent_step_id,
            parallel_group_id=event.parallel_group_id,
            step_id=event.step_id or event.event_id,
        )
        self._events.append(new_event)
        return new_event
    
    async def enqueue(self, event: TraceEvent):
        """Add event to SSE queue."""
        await self._queue.put(event)
    
    def get_replay_events(self, from_seq: int = 0) -> List[TraceEvent]:
        """Get events for SSE reconnection replay."""
        return [e for e in self._events if e.seq > from_seq]
    
    def mark_cancelled(self):
        """Mark the trace bus as cancelled."""
        self._cancelled = True
    
    @property
    def is_cancelled(self) -> bool:
        """Check if the trace bus has been cancelled."""
        return getattr(self, '_cancelled', False)
    
    def mark_superseded(self, new_generation_id: str):
        """Mark the trace bus as superseded by a new generation."""
        self._superseded = True
        self._superseded_by = new_generation_id
    
    @property
    def is_superseded(self) -> bool:
        """Check if the trace bus has been superseded."""
        return getattr(self, '_superseded', False)
    
    @property
    def superseded_by(self) -> Optional[str]:
        """Get the generation ID that superseded this one."""
        return getattr(self, '_superseded_by', None)
    
    @property
    def last_seq(self) -> int:
        return self._seq
    
    @property
    def runtime_started_at(self) -> float:
        return self._runtime_started_at


# Global trace bus registry (request-scoped, cleaned up after request)
_trace_buses: Dict[str, TraceEventBus] = {}


def get_trace_bus(request_id: str) -> Optional[TraceEventBus]:
    """Get trace bus for a request."""
    return _trace_buses.get(request_id)


def register_trace_bus(request_id: str, bus: TraceEventBus):
    """Register trace bus for a request."""
    _trace_buses[request_id] = bus


def unregister_trace_bus(request_id: str):
    """Clean up trace bus after request completes."""
    _trace_buses.pop(request_id, None)

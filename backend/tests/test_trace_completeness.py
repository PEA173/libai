"""
Trace Completeness Test - Verifies all required trace events are emitted
"""
import asyncio
import json
import httpx
import pytest


@pytest.mark.asyncio
async def test_basic_query_trace_events():
    """Test that basic query emits core trace events."""
    async with httpx.AsyncClient(base_url="http://127.0.0.1:8000") as client:
        async with client.stream('POST', '/api/ai/chat/stream',
            json={'messages': [{'role': 'user', 'content': 'hello'}]},
            timeout=30.0) as resp:
            
            trace_events = []
            async for line in resp.aiter_lines():
                if line.startswith('event: assistant_trace'):
                    pass
                elif line.startswith('data:') and 'trace_id' in line:
                    data = json.loads(line[5:])
                    trace_events.append(data.get('event_type'))
            
            # Core events must be present
            assert 'REQUEST_RECEIVED' in trace_events
            assert 'REQUEST_UNDERSTOOD' in trace_events
            assert 'CONSTRAINTS_LOCKED' in trace_events
            assert 'PLAN_CREATED' in trace_events
            assert 'TOOL_DECISION_STARTED' in trace_events
            assert 'TOOL_DECISION_COMPLETED' in trace_events
            assert 'FINAL_GATE_COMPLETED' in trace_events
            assert 'ANSWER_COMMITTED' in trace_events


@pytest.mark.asyncio
async def test_trace_event_ordering():
    """Test that trace events are emitted in correct order."""
    async with httpx.AsyncClient(base_url="http://127.0.0.1:8000") as client:
        async with client.stream('POST', '/api/ai/chat/stream',
            json={'messages': [{'role': 'user', 'content': 'hello'}]},
            timeout=30.0) as resp:
            
            trace_events = []
            async for line in resp.aiter_lines():
                if line.startswith('event: assistant_trace'):
                    pass
                elif line.startswith('data:') and 'trace_id' in line:
                    data = json.loads(line[5:])
                    trace_events.append(data.get('event_type'))
            
            # REQUEST_RECEIVED must come before REQUEST_UNDERSTOOD
            req_idx = trace_events.index('REQUEST_RECEIVED')
            understood_idx = trace_events.index('REQUEST_UNDERSTOOD')
            assert req_idx < understood_idx
            
            # QUALITY_GATE_STARTED must come before FINAL_GATE_COMPLETED (if present)
            if 'QUALITY_GATE_STARTED' in trace_events and 'FINAL_GATE_COMPLETED' in trace_events:
                qg_idx = trace_events.index('QUALITY_GATE_STARTED')
                fg_idx = trace_events.index('FINAL_GATE_COMPLETED')
                assert qg_idx < fg_idx


@pytest.mark.asyncio
async def test_trace_id_consistency():
    """Test that trace_id is consistent across all events."""
    async with httpx.AsyncClient(base_url="http://127.0.0.1:8000") as client:
        async with client.stream('POST', '/api/ai/chat/stream',
            json={'messages': [{'role': 'user', 'content': 'hello'}]},
            timeout=30.0) as resp:
            
            trace_events = []
            async for line in resp.aiter_lines():
                if line.startswith('event: assistant_trace'):
                    pass
                elif line.startswith('data:') and 'trace_id' in line:
                    data = json.loads(line[5:])
                    trace_events.append(data)
            
            if len(trace_events) >= 2:
                first_trace_id = trace_events[0]['trace_id']
                for evt in trace_events:
                    assert evt['trace_id'] == first_trace_id


@pytest.mark.asyncio
async def test_generation_id_consistency():
    """Test that generation_id is consistent across all events."""
    async with httpx.AsyncClient(base_url="http://127.0.0.1:8000") as client:
        async with client.stream('POST', '/api/ai/chat/stream',
            json={'messages': [{'role': 'user', 'content': 'hello'}]},
            timeout=30.0) as resp:
            
            trace_events = []
            async for line in resp.aiter_lines():
                if line.startswith('event: assistant_trace'):
                    pass
                elif line.startswith('data:') and 'trace_id' in line:
                    data = json.loads(line[5:])
                    trace_events.append(data)
            
            if len(trace_events) >= 2:
                first_gen_id = trace_events[0]['generation_id']
                for evt in trace_events:
                    assert evt['generation_id'] == first_gen_id


@pytest.mark.asyncio
async def test_request_id_consistency():
    """Test that request_id is consistent across all events."""
    async with httpx.AsyncClient(base_url="http://127.0.0.1:8000") as client:
        async with client.stream('POST', '/api/ai/chat/stream',
            json={'messages': [{'role': 'user', 'content': 'hello'}]},
            timeout=30.0) as resp:
            
            trace_events = []
            async for line in resp.aiter_lines():
                if line.startswith('event: assistant_trace'):
                    pass
                elif line.startswith('data:') and 'trace_id' in line:
                    data = json.loads(line[5:])
                    trace_events.append(data)
            
            if len(trace_events) >= 2:
                first_req_id = trace_events[0]['request_id']
                for evt in trace_events:
                    assert evt['request_id'] == first_req_id


@pytest.mark.asyncio
async def test_research_query_trace_events():
    """Test that research query emits additional trace events."""
    async with httpx.AsyncClient(base_url="http://127.0.0.1:8000") as client:
        async with client.stream('POST', '/api/ai/chat/stream',
            json={'messages': [{'role': 'user', 'content': '找5本起点男频都市高武小说'}]},
            timeout=60.0) as resp:
            
            trace_events = []
            async for line in resp.aiter_lines():
                if line.startswith('event: assistant_trace'):
                    pass
                elif line.startswith('data:') and 'trace_id' in line:
                    data = json.loads(line[5:])
                    trace_events.append(data.get('event_type'))
            
            # Research queries should have additional events
            assert 'RESEARCH_STARTED' in trace_events
            assert 'QUERY_STARTED' in trace_events
            assert 'QUERY_COMPLETED' in trace_events


if __name__ == "__main__":
    pytest.main([__file__, "-v"])

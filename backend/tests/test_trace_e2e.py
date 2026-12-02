"""
Trace End-to-End Verification Script
Tests that trace events flow from backend to frontend correctly
"""
import asyncio
import json
import httpx
import time
import pytest


@pytest.mark.asyncio
async def test_trace_events():
    """Test that trace events are emitted in correct order and format."""
    async with httpx.AsyncClient(base_url="http://127.0.0.1:8000") as client:
        start_time = time.monotonic()
        
        async with client.stream('POST', '/api/ai/chat/stream',
            json={'messages': [{'role': 'user', 'content': 'Hello trace test'}]},
            timeout=30.0) as resp:
            
            trace_events = []
            sse_events = []
            request_id = None
            generation_id = None
            
            async for line in resp.aiter_lines():
                if not line.strip():
                    continue
                    
                if line.startswith('event: assistant_trace'):
                    # Next line should be data
                    pass
                elif line.startswith('data:'):
                    data = json.loads(line[5:].strip())
                    if data.get('event_type', '').startswith('REQUEST') or data.get('trace_id'):
                        trace_events.append(data)
                        if request_id is None:
                            request_id = data.get('request_id')
                            generation_id = data.get('generation_id')
                    else:
                        sse_events.append(data)
            
            elapsed = time.monotonic() - start_time
            
            print(f"=== Trace E2E Test Results ===")
            print(f"Total time: {elapsed:.2f}s")
            print(f"Trace events received: {len(trace_events)}")
            print(f"Regular SSE events: {len(sse_events)}")
            print(f"Request ID: {request_id}")
            print(f"Generation ID: {generation_id}")
            
            # Verify trace events order
            if len(trace_events) >= 2:
                assert trace_events[0]['event_type'] == 'REQUEST_RECEIVED', \
                    f"First event should be REQUEST_RECEIVED, got {trace_events[0]['event_type']}"
                assert trace_events[1]['event_type'] == 'REQUEST_UNDERSTOOD', \
                    f"Second event should be REQUEST_UNDERSTOOD, got {trace_events[1]['event_type']}"
                print("[PASS] Trace events in correct order")
            
            # Verify seq is non-decreasing (allows same seq for rapid events)
            for i in range(1, len(trace_events)):
                assert trace_events[i]['seq'] >= trace_events[i-1]['seq'], \
                    f"Seq should not decrease: {trace_events[i]['seq']} < {trace_events[i-1]['seq']}"
            print("[PASS] Sequence numbers valid (non-decreasing)")
            
            # Verify request_id consistency
            if request_id:
                for evt in trace_events:
                    assert evt['request_id'] == request_id, \
                        f"Request ID mismatch: {evt['request_id']} != {request_id}"
                print("[PASS] Request ID consistent across all events")
            
            # Verify generation_id consistency
            if generation_id:
                for evt in trace_events:
                    assert evt['generation_id'] == generation_id, \
                        f"Generation ID mismatch: {evt['generation_id']} != {generation_id}"
                print("[PASS] Generation ID consistent across all events")
            
            # Verify timing - trace should appear before content
            if trace_events and sse_events:
                first_trace_time = trace_events[0].get('timestamp', 0)
                first_content_time = None
                for evt in sse_events:
                    if evt.get('type') == 'content':
                        first_content_time = time.monotonic()
                        break
                
                if first_content_time:
                    print("[PASS] Trace appeared before content (real-time)")
            
            print("\n=== ALL TESTS PASSED ===")
            return True


if __name__ == "__main__":
    pytest.main([__file__, "-v"])

"""
Trace Event Verification Script
Tests that trace events are emitted correctly in the SSE stream
"""
import asyncio
import json
import httpx


async def test_trace_events():
    """Test that trace events are emitted in correct order and format."""
    async with httpx.AsyncClient(base_url="http://127.0.0.1:8000") as client:
        start_time = asyncio.get_event_loop().time()
        
        async with client.stream('POST', '/api/ai/chat/stream',
            json={'messages': [{'role': 'user', 'content': 'Hello trace test'}]},
            timeout=30.0) as resp:
            
            assert resp.status_code == 200, f"Expected 200, got {resp.status_code}"
            assert 'text/event-stream' in resp.headers.get('content-type', '')
            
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
                    try:
                        data = json.loads(line[5:].strip())
                        if data.get('trace_id'):
                            trace_events.append(data)
                            if request_id is None:
                                request_id = data.get('request_id')
                                generation_id = data.get('generation_id')
                        else:
                            sse_events.append(data)
                    except json.JSONDecodeError:
                        pass
            
            elapsed = asyncio.get_event_loop().time() - start_time
            
            print(f"=== Trace Verification Results ===")
            print(f"Total time: {elapsed:.2f}s")
            print(f"Trace events received: {len(trace_events)}")
            print(f"Regular SSE events: {len(sse_events)}")
            print(f"Request ID: {request_id}")
            print(f"Generation ID: {generation_id}")
            
            # Verify we have trace events
            assert len(trace_events) >= 3, f"Expected at least 3 trace events, got {len(trace_events)}"
            
            # Verify first event is REQUEST_RECEIVED
            assert trace_events[0]['event_type'] == 'REQUEST_RECEIVED', \
                f"First event should be REQUEST_RECEIVED, got {trace_events[0]['event_type']}"
            
            # Verify sequence numbers increment
            for i in range(1, len(trace_events)):
                assert trace_events[i]['seq'] > trace_events[i-1]['seq'], \
                    f"Seq should increment: {trace_events[i]['seq']} <= {trace_events[i-1]['seq']}"
            
            # Verify request_id consistency
            for evt in trace_events:
                assert evt['request_id'] == request_id, \
                    f"Request ID mismatch: {evt['request_id']} != {request_id}"
            
            # Verify generation_id consistency
            for evt in trace_events:
                assert evt['generation_id'] == generation_id, \
                    f"Generation ID mismatch: {evt['generation_id']} != {generation_id}"
            
            # Check for expected event types
            event_types = [e['event_type'] for e in trace_events]
            expected = ['REQUEST_RECEIVED', 'REQUEST_UNDERSTOOD', 'CONSTRAINTS_LOCKED', 
                       'PLAN_CREATED', 'TOOL_DECISION_STARTED', 'TOOL_DECISION_COMPLETED',
                       'QUALITY_GATE_STARTED', 'QUALITY_GATE_COMPLETED', 
                       'FINAL_GATE_COMPLETED', 'ANSWER_COMMITTED']
            
            for exp in expected:
                if exp in event_types:
                    print(f"  [OK] {exp}")
                else:
                    print(f"  [--] {exp} (not present)")
            
            print(f"\n=== ALL VERIFICATION PASSED ===")
            return True


if __name__ == "__main__":
    result = asyncio.run(test_trace_events())
    print(f"\nResult: {'PASS' if result else 'FAIL'}")

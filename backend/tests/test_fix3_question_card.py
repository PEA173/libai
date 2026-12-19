import sys
sys.path.insert(0, 'backend')
from app.core import agent_cards, agent_events, agent_tasks

def test_question_card_lifecycle(tmp_path):
    db = str(tmp_path / 't.db')
    card = agent_cards.create_card('s1', 'question',
        {'call_id': 'q-1', 'questions': [{'id': 'a', 'question': '选哪个？'}]},
        ttl_seconds=3600, db_path=db)
    assert card and card['type'] == 'question' and card['status'] == 'pending'
    done = agent_cards.resolve_by_payload_match('s1', 'question', 'call_id', 'q-1',
                                                {'answered': True}, db_path=db)
    assert done and done['status'] == 'resolved'

def test_event_attribution_creates_task(tmp_path):
    db = str(tmp_path / 't.db')
    assert agent_events.record('tool_call', session_id='s2', turn_id='turn-9',
                               result={'tool': 'x'}, db_path=db)
    evs = agent_events.query(session_id='s2', db_path=db)
    assert evs and evs[0]['task_id'] and evs[0]['turn_id'] == 'turn-9'
    snap = agent_tasks.get_snapshot('s2', db_path=db)
    assert snap and snap['status'] == 'running'
    assert evs[0]['task_id'] == snap['task_id']

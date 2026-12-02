import { describe, it, expect, beforeEach } from 'vitest';
import { useDebateStore } from '../useDebateStore';

describe('useDebateStore authoritative session', () => {
  beforeEach(() => useDebateStore.getState().clear());

  it('setDebate sets id and topic', () => {
    useDebateStore.getState().setDebate(123, 'test topic');
    const s = useDebateStore.getState();
    expect(s.debateId).toBe(123);
    expect(s.topic).toBe('test topic');
  });

  it('setHistory updates history, status, snapshot', () => {
    const msgs = [{ id: 1, agent_name: 'PlotAgent', color: 'var(--ds-error)', content: 'hi', round_number: 1, created_at: '', is_oracle: 0 } as any];
    useDebateStore.getState().setHistory(msgs, 'debating', 1, [], { provider: 'openai', model_id: 'gpt-4', model_name: 'GPT' });
    const s = useDebateStore.getState();
    expect(s.history.length).toBe(1);
    expect(s.status).toBe('debating');
    expect(s.snapshot?.model_id).toBe('gpt-4');
  });

  it('stream lifecycle', () => {
    useDebateStore.getState().startStream('PlotAgent');
    expect(useDebateStore.getState().streamingAgent).toBe('PlotAgent');
    useDebateStore.getState().appendChunk('hello');
    useDebateStore.getState().appendChunk(' world');
    expect(useDebateStore.getState().streamingContent).toBe('hello world');
    const msg = { id: 2, agent_name: 'PlotAgent', color: 'var(--ds-error)', content: 'hello world', round_number: 1, created_at: '' } as any;
    useDebateStore.getState().completeStream(msg);
    expect(useDebateStore.getState().history.length).toBe(1);
    expect(useDebateStore.getState().streamingAgent).toBeNull();
  });

  it('mute transition', () => {
    useDebateStore.getState().setMuted(['PlotAgent']);
    expect(useDebateStore.getState().mutedAgents).toContain('PlotAgent');
    useDebateStore.getState().setMuted([]);
    expect(useDebateStore.getState().mutedAgents.length).toBe(0);
  });

  it('oracle is_oracle preserved', () => {
    const msgs = [
      { id: 1, agent_name: 'AuthorOracle', color: 'var(--ds-accent)', content: 'oracle', round_number: 0, is_oracle: 1 } as any,
      { id: 2, agent_name: 'PlotAgent', color: 'var(--ds-error)', content: 'plot', round_number: 1, is_oracle: 0 } as any,
    ];
    useDebateStore.getState().setHistory(msgs, 'debating');
    const s = useDebateStore.getState();
    expect(s.history[0].is_oracle).toBe(1);
    expect(s.history[1].is_oracle).toBe(0);
  });
});

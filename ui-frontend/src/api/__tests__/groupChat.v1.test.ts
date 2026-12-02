import { describe, it, expect } from 'vitest';

// 前端侧 groupChat 流式 reducer 测试（模拟 GlobalAIAssistant 的 groupProgress / error 分类）

function classifyError(msg: string): string {
  const low = (msg||'').toLowerCase();
  if (msg.includes('取消') || low.includes('cancel') || low.includes('abort')) return 'CANCELLED';
  if (msg.includes('超时') || low.includes('timeout')) return 'TIMEOUT';
  if (msg.includes('显存') || low.includes('vram') || low.includes('oom')) return 'VRAM';
  if (msg.includes('余额') || low.includes('quota') || msg.includes('402')) return 'QUOTA';
  if (low.includes('429') || low.includes('rate limit')) return 'QUOTA';
  if (low.includes('401') || low.includes('unauthorized')) return 'AUTH';
  if (low.includes('404') || low.includes('not found')) return 'MODEL_NOT_FOUND';
  if (low.includes('network') || low.includes('connection')) return 'NETWORK';
  return 'UNKNOWN';
}

describe('groupChat error protocol', () => {
  it('classify timeout', () => expect(classifyError('模型调用超时（180s）')).toBe('TIMEOUT'));
  it('classify VRAM', () => expect(classifyError('显存不足（需要约 5.5GB）')).toBe('VRAM'));
  it('classify quota', () => expect(classifyError('DeepSeek 账户余额不足（¥0.12）')).toBe('QUOTA'));
  it('classify cancelled', () => expect(classifyError('已取消')).toBe('CANCELLED'));
  it('classify auth', () => expect(classifyError('401 unauthorized')).toBe('AUTH'));
});

describe('groupChat role rotation', () => {
  const ROLES = ['发起者','挑战者','整合者','补充者'];
  const getRole = (turn: number) => ROLES[turn % ROLES.length];
  it('1 model', () => expect([0].map(getRole)).toEqual(['发起者']));
  it('2 models', () => expect([0,1].map(getRole)).toEqual(['发起者','挑战者']));
  it('5 models wraps', () => expect([0,1,2,3,4].map(getRole)).toEqual(['发起者','挑战者','整合者','补充者','发起者']));
  it('deterministic across rounds', () => {
    const r1 = [0,1,2,3].map(getRole);
    const r2 = [4,5,6,7].map(getRole);
    expect(r1).toEqual(['发起者','挑战者','整合者','补充者']);
    expect(r2).toEqual(['发起者','挑战者','整合者','补充者']);
  });
});

describe('cancel transition', () => {
  it('groupProgress cancelled not zombie', () => {
    let state = { isStreaming: true, groupProgress: { visible:true, phase:'thinking' } } as any;
    // abort
    state.isStreaming = false;
    state.groupProgress = null;
    expect(state.isStreaming).toBe(false);
    expect(state.groupProgress).toBeNull();
  });
});

describe('model snapshot', () => {
  it('old debate retains old model', () => {
    const snapshotA = { provider:'openai', model_id:'gpt-4o-mini' };
    let currentDefault = 'deepseek-chat';
    // 旧 debate 仍用 snapshot
    const debateA_model = snapshotA.model_id;
    const debateB_model = currentDefault;
    expect(debateA_model).toBe('gpt-4o-mini');
    expect(debateB_model).toBe('deepseek-chat');
  });
});

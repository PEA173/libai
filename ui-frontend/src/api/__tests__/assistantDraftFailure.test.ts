/**
 * 「AI 帮我先写几条」跑完 4 分半、一条方案都没多出来时，界面必须说清真因。
 *
 * 实测（2026-09-26 小白走查第 1 格）：后端因输出被 token 上限截断而返回
 * 200 + candidates: []，前端只弹一条 3 秒的「AI 未返回方案，请重试」，
 * 用户既不知道钱花在哪、也不知道该重试还是该改提示词。
 */
import { describe, it, expect } from 'vitest';
import { describeAssistantFailure } from '../incubate';
import type { AssistantResult } from '../incubate';

function result(over: Partial<AssistantResult>): AssistantResult {
  return { analysis: '', advice: '', candidates: [], ...over };
}

describe('describeAssistantFailure', () => {
  it('后端给了降级原因时原样转达，不改成笼统的「请重试」', () => {
    const msg = describeAssistantFailure(
      result({ degraded: true, reason: '模型输出被 8000 token 上限截断，JSON 没写完；一条完整的都没抢救回来，请重新生成' }),
    );
    expect(msg).toContain('截断');
    expect(msg).not.toBe('AI 未返回方案，请重试');
  });

  it('请求整个失败（返回 null）时说清是没拿到结果', () => {
    expect(describeAssistantFailure(null)).toContain('没有返回');
  });

  it('没给原因也不空话：点名是「一条候选都没解析出来」', () => {
    const msg = describeAssistantFailure(result({ analysis: '一些分析文字' }));
    expect(msg).toContain('候选');
  });
});

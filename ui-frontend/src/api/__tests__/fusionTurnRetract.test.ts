// @vitest-environment jsdom
/** 熔炼续轮整轮撤回：timeline 只删 text/thinking，保留工具步 */
import { describe, it, expect, vi } from 'vitest';

vi.mock('../client', () => ({
  default: { get: vi.fn(), post: vi.fn() },
  aiClient: { post: vi.fn() },
  unwrapData: (resp: any) => resp?.data ?? resp,
}));

import { retractTurnTimeline, type MessageTimelineItem } from '../ai';

const tool = (id: string): MessageTimelineItem => ({
  kind: 'tool',
  call: { id, name: 'read_fusion_source_chapter', status: 'success' },
});

describe('retractTurnTimeline', () => {
  it('工具步与正文交错时只删正文/思考', () => {
    const tl: MessageTimelineItem[] = [
      { kind: 'thinking', text: '想' },
      tool('a'),
      { kind: 'text', text: '第一遍' },
      tool('b'),
      { kind: 'text', text: '尾巴' },
    ];
    expect(retractTurnTimeline(tl)).toEqual([tool('a'), tool('b')]);
  });

  it('无工具步时清空', () => {
    expect(retractTurnTimeline([{ kind: 'text', text: 'x' }])).toEqual([]);
    expect(retractTurnTimeline([])).toEqual([]);
  });
});

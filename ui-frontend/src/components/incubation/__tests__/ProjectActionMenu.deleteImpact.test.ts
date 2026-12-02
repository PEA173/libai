// @vitest-environment jsdom
/**
 * 删除确认的影响面披露必须只报「真正存在的类型」。
 * 实测：一个只有 3 张灵感卡的项目，弹窗写着「3 张来源卡（含拆书成果）」，
 * 而拆书成果是这个项目里最贵、最不可再生的东西，虚报会让用户误判在删什么。
 */
import { describe, it, expect } from 'vitest';
import { describeDeleteImpact } from '../projectDelete';
import type { IncubationProject } from '@/types/incubation';

function projectWith(cards: Array<{ type: string }>, filledStages = 2): IncubationProject {
  const stage_contents: Record<string, { draft: string }> = {};
  for (let i = 0; i < filledStages; i += 1) stage_contents[`s${i}`] = { draft: 'x' };
  return {
    project_id: 'p1',
    project_name: '测试项目',
    stage_contents,
    ai_content: { source_cards: cards },
  } as unknown as IncubationProject;
}

describe('describeDeleteImpact', () => {
  it('只有灵感卡时不得声称含拆书成果', () => {
    const text = describeDeleteImpact(projectWith([{ type: 'inspiration' }, { type: 'inspiration' }]));
    expect(text).toContain('2 张来源卡');
    expect(text).not.toContain('拆书');
  });

  it('来源卡要按类型点名，不只报总数', () => {
    const text = describeDeleteImpact(
      projectWith([{ type: 'inspiration' }, { type: 'ranking' }, { type: 'ranking' }]),
    );
    expect(text).toContain('灵感 1');
    expect(text).toContain('扫榜 2');
  });

  it('真有拆书卡时才写拆书，并给出张数', () => {
    const text = describeDeleteImpact(
      projectWith([{ type: 'book_analysis' }, { type: 'inspiration' }]),
    );
    expect(text).toContain('拆书 1');
  });

  it('一张卡都没有时不编造卡数', () => {
    const text = describeDeleteImpact(projectWith([]));
    expect(text).not.toContain('来源卡');
    expect(text).toContain('2 个已填阶段');
  });
});

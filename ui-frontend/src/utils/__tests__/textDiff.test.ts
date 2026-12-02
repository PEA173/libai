/** 双流派融合②：AI 改动前后对比（中文分句 diff） */
import { describe, it, expect } from 'vitest';
import { diffSegments, diffStats, splitSentences } from '@/utils/textDiff';

describe('splitSentences', () => {
  it('按中文标点切句并保留标点', () => {
    expect(splitSentences('他推开门。屋里没人！')).toEqual(['他推开门。', '屋里没人！']);
  });
});

describe('diffSegments', () => {
  it('完全没改动时只有一条 same', () => {
    expect(diffSegments('同一段话。', '同一段话。')).toEqual([{ op: 'same', text: '同一段话。' }]);
  });

  it('换掉中间一句：保留首尾，中间成对 del/add', () => {
    const out = diffSegments('他推开门。屋里没人。他退了出去。', '他推开门。屋里站着一个陌生人。他退了出去。');
    expect(out[0]).toMatchObject({ op: 'same', text: '他推开门。' });
    expect(out[out.length - 1]).toMatchObject({ op: 'same', text: '他退了出去。' });
    expect(out.some((s) => s.op === 'del' && s.text.includes('没人'))).toBe(true);
    expect(out.some((s) => s.op === 'add' && s.text.includes('陌生人'))).toBe(true);
  });

  it('整段替换（无标点的长句）退化为 del + add', () => {
    const out = diffSegments('一整段没有标点的文字', '另一整段没有标点的文字');
    expect(out.map((s) => s.op)).toEqual(['del', 'add']);
  });

  it('新增/删除整段', () => {
    expect(diffSegments('', '新写的一段。')).toEqual([{ op: 'add', text: '新写的一段。' }]);
    expect(diffSegments('原文。', '')).toEqual([{ op: 'del', text: '原文。' }]);
  });

  it('【G-16 闭环】逐字精细 Diff：修改字词时精准定位增删字，不粗暴整句划红', () => {
    const before = '林风推开大门，慢慢走进了阴暗的地下室。';
    const after = '林风小心翼翼推开大门，悄悄走进了阴暗的地下室。';
    const out = diffSegments(before, after, { charLevel: true });

    // 验证 "小心翼翼" 与 "悄悄" 为 add，"慢慢" 为 del，其余保持 same
    expect(out.some((s) => s.op === 'add' && s.text.includes('小心翼翼'))).toBe(true);
    expect(out.some((s) => s.op === 'add' && s.text.includes('悄悄'))).toBe(true);
    expect(out.some((s) => s.op === 'del' && s.text.includes('慢慢'))).toBe(true);
    expect(out.some((s) => s.op === 'same' && s.text.includes('推开大门'))).toBe(true);
    expect(out.some((s) => s.op === 'same' && s.text.includes('走进了阴暗的地下室。'))).toBe(true);

    const stats = diffStats(before, after, { charLevel: true });
    // 新增 "小心翼翼"(4) + "悄悄"(2) = 6 字，删除 "慢慢"(2) = 2 字
    expect(stats.added).toBe(6);
    expect(stats.removed).toBe(2);
  });
});

describe('diffStats', () => {
  it('统计增删字数', () => {
    const { added, removed } = diffStats('他推开门。屋里没人。', '他推开门。屋里站着一个陌生人。');
    expect(removed).toBeGreaterThan(0);
    expect(added).toBeGreaterThan(removed);
  });

  it('未改动时增删为 0', () => {
    expect(diffStats('一样。', '一样。')).toEqual({ added: 0, removed: 0 });
  });
});

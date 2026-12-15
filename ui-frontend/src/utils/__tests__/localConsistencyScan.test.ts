import { describe, it, expect } from 'vitest';
import {
  scanHighFreqWords,
  scanLocalConsistency,
} from '../localConsistencyScan';

describe('localConsistencyScan', () => {
  it('高频词透镜能检出重复 >= 4 次的口癖词并忽略语法虚词', () => {
    const text =
      '林尘微微一笑，又微微抬头，目光微微一沉，手掌微微收紧。' +
      '他缓步向前，突然停住，突然转身，突然拔剑，突然大喝一声。' +
      '我们没有办法，我们没有退路，我们没有选择，我们没有时间。';
    const hits = scanHighFreqWords(text, 4);
    const words = hits.map((h) => h.word);
    expect(words).toContain('微微');
    expect(words).toContain('突然');
    expect(words).not.toContain('我们');
    expect(words).not.toContain('没有');
  });

  it('防吃书初筛覆盖 5 类缺陷：断层、重名、错名、性别错位、已故复现', () => {
    const report = scanLocalConsistency({
      currentChapterNo: 5,
      currentText:
        '林尘推开门，林辰笑着迎了上来。林尘转过身，她把长剑插回剑鞘。老宗主站在大殿正中喝茶。',
      chapters: [
        { id: 'c1', title: '第1章 初入山门', chapterNum: 1 },
        { id: 'c3', title: '第3章 试炼开始', chapterNum: 3 },
        { id: 'c4', title: '第4章 试炼开始', chapterNum: 4 },
        { id: 'c5', title: '第3章 试炼开始', chapterNum: 5 },
      ],
      characters: [
        { name: '林尘', gender: '男', status: '存活' },
        { name: '老宗主', gender: '男', status: '已故' },
      ],
    });

    const kinds = new Set(report.issues.map((i) => i.kind));
    expect(kinds.has('chapter_gap')).toBe(true);
    expect(kinds.has('duplicate_title')).toBe(true);
    expect(kinds.has('name_typo')).toBe(true);
    expect(kinds.has('gender_mismatch')).toBe(true);
    expect(kinds.has('deceased_reappear')).toBe(true);
  });

  it('已故角色出现在回忆语境中不误报', () => {
    const report = scanLocalConsistency({
      currentChapterNo: 6,
      currentText: '林尘看着桌上的玉佩，忽然想起当年老宗主生前留下的遗言，心中酸楚。',
      chapters: [{ id: 'c1', title: '第1章 追忆', chapterNum: 1 }],
      characters: [{ name: '老宗主', gender: '男', status: '已故' }],
    });
    expect(report.issues.some((i) => i.kind === 'deceased_reappear')).toBe(false);
  });
});

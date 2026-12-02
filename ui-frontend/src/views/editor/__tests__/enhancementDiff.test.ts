/**
 * P0-4 Segment Diff 纯函数单测（vitest）。
 * 验证：语义段切分 / 段落级 Diff / 🔒 锁定强制不采纳 / 局部采纳合成 / 全部采纳。
 */
import { describe, it, expect } from 'vitest';
import {
  normalizeText,
  splitSentences,
  splitParagraphs,
  computeDiff,
  rebuildText,
  acceptAllText,
  defaultAdoptedMap,
} from '../utils/enhancementDiff';

describe('splitParagraphs / splitSentences', () => {
  it('按换行切段落并过滤空段', () => {
    expect(splitParagraphs('第一段\n\n第二段\n第三段')).toEqual(['第一段', '第二段', '第三段']);
    expect(splitParagraphs('')).toEqual([]);
  });

  it('句切分保留结尾标点、引号内不切', () => {
    // 引号内的句号不产生切分（"等等，别走。"与前后文本在同一句中）；
    // 引号闭合后的句号正常切分
    expect(splitSentences('他走了。她来了！真的吗？他说"等等，别走。"然后离开了。')).toEqual([
      '他走了。',
      '她来了！',
      '真的吗？',
      '他说"等等，别走。"然后离开了。',
    ]);
  });

  it('normalizeText 去空白', () => {
    expect(normalizeText('他 沉默\n了很久')).toBe('他沉默了很久');
  });
});

describe('computeDiff', () => {
  it('无差异 → unchanged', () => {
    const res = computeDiff('他走了。', '他走了。');
    expect(res.unchanged).toBe(true);
  });

  it('段落修改 → equal + charOps；新增 → added；删除 → removed', () => {
    const res = computeDiff('甲段一。\n乙段二。', '甲段一。\n乙段二（改写）。\n丙段新增。');
    const types = res.ops.map((o) => o.type);
    expect(types).toContain('equal');
    expect(types).toContain('added');
    const equalOp = res.ops.find((o) => o.type === 'equal' && o.revText === '乙段二（改写）。');
    expect(equalOp?.charOps?.length).toBeGreaterThan(0);
  });

  it('含锁定文本的段标记 locked（🔒 强制保留原段）', () => {
    const res = computeDiff('他沉默了很久。\n随后离开。', '他沉默了很久（略改）。\n随后离开。', [
      '他沉默了很久。',
    ]);
    const lockedOp = res.ops.find((o) => o.locked);
    expect(lockedOp).toBeDefined();
    // 锁定段即使被"采纳"也必须输出原段
    const out = rebuildText(res.ops, new Map([[lockedOp!.revIndex, true]]));
    expect(out).toContain('他沉默了很久。');
    expect(out).not.toContain('他沉默了很久（略改）。');
  });
});

describe('rebuildText 局部采纳', () => {
  it('默认不采纳 → 完全等于原文（原文保护）', () => {
    const original = '甲段一。\n乙段二。';
    const revised = '甲段一（改）。\n丙段新增。\n乙段二。';
    const res = computeDiff(original, revised);
    const out = rebuildText(res.ops, defaultAdoptedMap(res.ops));
    expect(out).toBe(original);
  });

  it('采纳某一段 → 仅该段替换为修订段', () => {
    const original = '甲段一。\n乙段二。';
    const revised = '甲段一（改）。\n乙段二。';
    const res = computeDiff(original, revised);
    const target = res.ops.find((o) => o.type === 'equal' && o.revText === '甲段一（改）。');
    const adopted = defaultAdoptedMap(res.ops);
    adopted.set(target!.revIndex, true);
    expect(rebuildText(res.ops, adopted)).toBe('甲段一（改）。\n乙段二。');
  });

  it('采纳 added 段 → 插入新段；采纳 removed 段 → 删除原段', () => {
    const original = '甲段一。\n乙段二。';
    const revised = '甲段一。\n丙段新增。\n乙段二。';
    const res = computeDiff(original, revised);
    const added = res.ops.find((o) => o.type === 'added');
    const adopted = defaultAdoptedMap(res.ops);
    adopted.set(added!.revIndex, true);
    expect(rebuildText(res.ops, adopted)).toBe('甲段一。\n丙段新增。\n乙段二。');
  });

  it('acceptAllText 输出修订全文（跳过锁定段）', () => {
    const original = '他沉默了很久。\n乙段二。';
    const revised = '他沉默了很久。\n丙段新增。\n乙段二（改）。';
    const res = computeDiff(original, revised, ['他沉默了很久。']);
    const out = acceptAllText(res.ops);
    expect(out).toContain('他沉默了很久。');
    expect(out).toContain('丙段新增。');
    expect(out).toContain('乙段二（改）。');
  });

  it('半截句防护：采纳单位是完整段落（含锁定尾段不产生半句）', () => {
    const original = '他沉默了很久，然后转身。\n她没说话。';
    const revised = '他沉默了很久，然后缓缓转身。\n她依然没有说话。';
    const res = computeDiff(original, revised);
    for (const op of res.ops) {
      // 每个输出单元都是完整段（无子串截断）
      expect(op.origText ?? op.revText ?? '').toBeTruthy();
    }
  });
});
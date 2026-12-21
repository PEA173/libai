import { describe, expect, it } from 'vitest';
import { evaluateWriteGate } from '../writeStreamGate';

const cleanPara = '林澈推开桥洞的铁门，潮气扑面而来。他把铜钥匙攥紧，听见远处传来十三下钟声，心里忽然有了决断。';

describe('evaluateWriteGate（续写门禁拦截）', () => {
  it('后端 defects 非空（hook/state）→ 拦截并明示中文原因', () => {
    const r = evaluateWriteGate({
      text: cleanPara, existingText: '原文。', targetWords: 0,
      report: { defects: ['hook', 'state'], hook_ok: false, state_changed: false },
    });
    expect(r.blocked).toBe(true);
    expect(r.reasons.join('；')).toContain('章末钩子');
    expect(r.reasons.join('；')).toContain('人物状态');
  });

  it('无门禁报告（流异常结束）→ fail-closed 拦截', () => {
    const r = evaluateWriteGate({ text: cleanPara, existingText: '', targetWords: 0, report: undefined });
    expect(r.blocked).toBe(true);
    expect(r.reasons.join('；')).toContain('未收到门禁报告');
  });

  it('重复拼接：同段落重复出现 → 拦截', () => {
    const scene = '黑伞女子收起伞，站在桥头看着林澈，雨水顺着伞尖一滴滴落在青石板上。';
    const r = evaluateWriteGate({
      text: `${scene}\n\n${scene}\n\n他转身走向雾里，脚步没有停。`,
      existingText: '原文。', targetWords: 0, report: { defects: [] },
    });
    expect(r.blocked).toBe(true);
    expect(r.reasons.join('；')).toContain('重复');
  });

  it('重复拼接：与已有正文段落重复 → 拦截', () => {
    const scene = '黑伞女子收起伞，站在桥头看着林澈，雨水顺着伞尖一滴滴落在青石板上。';
    const r = evaluateWriteGate({
      text: `${scene}\n\n他转身走向雾里，脚步没有停。`,
      existingText: scene, targetWords: 0, report: { defects: [] },
    });
    expect(r.blocked).toBe(true);
    expect(r.reasons.join('；')).toContain('重复');
  });

  it('半截句：未闭合引号 + 碎片段落 → 拦截', () => {
    const r = evaluateWriteGate({
      text: '她抬起头，轻声说。\n\n"你\n\n林澈\n\n远处\n\n他',
      existingText: '原文。', targetWords: 0, report: { defects: [] },
    });
    expect(r.blocked).toBe(true);
    expect(r.reasons.join('；')).toMatch(/半截|未闭合|碎片/);
  });

  it('半截句：结尾停在逗号 → 拦截', () => {
    const r = evaluateWriteGate({
      text: '林澈推开铁门，正要迈步进去，忽然听见身后有人喊他的名字，',
      existingText: '原文。', targetWords: 0, report: { defects: [] },
    });
    expect(r.blocked).toBe(true);
    expect(r.reasons.join('；')).toContain('半截');
  });

  it('字数偏差超 ±50%：目标500出1108 → 拦截并明示数字', () => {
    const text = '雾'.repeat(1107) + '。';
    const r = evaluateWriteGate({
      text, existingText: '原文。', targetWords: 500, report: { defects: [] },
    });
    expect(r.blocked).toBe(true);
    expect(r.actualWords).toBe(1108);
    expect(r.reasons.join('；')).toContain('500');
    expect(r.reasons.join('；')).toContain('1108');
  });

  it('字数偏差超 ±50%：目标800只出200 → 拦截', () => {
    const r = evaluateWriteGate({
      text: '雾'.repeat(199) + '。', existingText: '', targetWords: 800, report: { defects: [] },
    });
    expect(r.blocked).toBe(true);
    expect(r.reasons.join('；')).toContain('字数');
  });

  it('正常过门禁：无 defects、无重复半截、字数在 ±50% 内 → 放行', () => {
    const r = evaluateWriteGate({
      text: cleanPara, existingText: '原文第一段。', targetWords: 60,
      report: { defects: [], hook_ok: true, state_changed: true, dup_ratio: 0 },
    });
    expect(r.blocked).toBe(false);
    expect(r.reasons).toEqual([]);
  });

  it('爽点消解 defect → 拦截并明示（线C）', () => {
    const r = evaluateWriteGate({
      text: cleanPara, existingText: '原文。', targetWords: 0,
      report: {
        defects: ['pressure_dissolved_free'],
        continuation_quality: {
          passed: false,
          issues: [{ code: 'pressure_dissolved_free', message: '爽点消解：核心压力被免费化解' }],
        },
      },
    });
    expect(r.blocked).toBe(true);
    expect(r.reasons.join('；')).toContain('爽点消解');
  });

  it('defects 截断时 quality.issues 兜底明示编造前文（线C）', () => {
    const r = evaluateWriteGate({
      text: cleanPara, existingText: '原文。', targetWords: 0,
      report: {
        defects: ['hook', 'state', 'gain'],
        continuation_quality: {
          passed: false,
          issues: [{ code: 'fabricated_prior', message: '编造前文：追述了前文不存在的经历' }],
        },
      },
    });
    expect(r.blocked).toBe(true);
    expect(r.reasons.join('；')).toContain('编造前文');
  });

  it('目标0不限定字数 → 不因字数拦截', () => {
    const r = evaluateWriteGate({
      text: cleanPara, existingText: '', targetWords: 0, report: { defects: [] },
    });
    expect(r.blocked).toBe(false);
  });
});

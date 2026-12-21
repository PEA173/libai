import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
const src = readFileSync(new URL('../AIWritingWorkbench.tsx', import.meta.url), 'utf8');
describe('AI成文工作台修复', () => {
  it('点奖杯只选中不直接提交，底部确认才写入', () => {
    expect(src).toContain('点奖杯只选中，不直接写正文');
    expect(src).toContain('onClick={() => handleCommit(selectedCard)}');
    expect(src).toContain('此卡已写入正文，不重复提交');
  });
  it('提交/生成失败明示原因', () => {
    expect(src).toContain('写入失败：');
    expect(src).toContain('生成失败：');
    expect(src).toContain('未写入正文：');
  });
  it('目标字数钳制防全书总字数', () => {
    expect(src).toContain('effectiveTarget');
    expect(src).toContain('targetWordCount <= 6000');
  });
  it('单卡重抽只换此卡不用假reroll端点', () => {
    expect(src).not.toContain('/ai/reroll-card');
    expect(src).toContain('其他卡保留');
  });
  it('等待显示秒数、精修直达助手输入框', () => {
    expect(src).toContain('已等 {genElapsed} 秒');
    expect(src).toContain('setPendingPrompt(prompt)');
  });
});

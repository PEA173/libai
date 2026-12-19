import { describe, expect, it } from 'vitest';
import { judgeLeaderMode } from '../autoLeaderMode';

describe('指挥模式自适应判定', () => {
  it('复杂多步任务自动开：全软件排查+修', () => {
    const v = judgeLeaderMode({ text: '这样的没仔细的地方还有哪些，全软件排查一遍并修完' });
    expect(v.active).toBe(true);
    expect(v.signals.length).toBeGreaterThan(0);
    expect(v.why).toContain('自动进入指挥模式');
  });

  it('范围+两段式自动开', () => {
    const v = judgeLeaderMode({ text: '把所有平台的榜单都检查一下，有问题的改掉' });
    expect(v.active).toBe(true);
  });

  it('枚举多条任务自动开', () => {
    const v = judgeLeaderMode({ text: '1. 查封面尺寸 2. 改导出逻辑 3. 验七个平台 4. 写汇报' });
    expect(v.active).toBe(true);
  });

  it('简单聊天不开', () => {
    expect(judgeLeaderMode({ text: '你好' }).active).toBe(false);
    expect(judgeLeaderMode({ text: '这是什么意思？' }).active).toBe(false);
  });

  it('单步写作不开：续写/润色/写一章', () => {
    expect(judgeLeaderMode({ text: '帮我续写下一段' }).active).toBe(false);
    expect(judgeLeaderMode({ text: '润色一下这一段，改得有画面感一点' }).active).toBe(false);
    expect(judgeLeaderMode({ text: '写一章主角进城的戏' }).active).toBe(false);
  });

  it('长描述+分析词自动开', () => {
    const text = '分析一下现在扫榜数据为什么和熔炼候选对不上，' + '把证据链逐条列出来再给结论，'.repeat(8);
    expect(judgeLeaderMode({ text }).active).toBe(true);
  });

  it('逐轮重判不锁死：复杂后跟简单自动关', () => {
    expect(judgeLeaderMode({ text: '全软件逐页检查边边角落并修复' }).active).toBe(true);
    expect(judgeLeaderMode({ text: '好的，谢谢' }).active).toBe(false);
  });

  it('工具史加分但单独不触发', () => {
    expect(judgeLeaderMode({ text: '继续', hasToolHistory: true }).active).toBe(false);
  });

  it('子代理委派：大任务自动派，指挥模式小任务不派', () => {
    const big = judgeLeaderMode({ text: '这样的没仔细的地方还有哪些，全软件排查一遍并修完' });
    expect(big.active).toBe(true);
    expect(big.delegate).toBe(true);
    const small = judgeLeaderMode({ text: '分析一下这本书的结构并给建议' });
    expect(small.delegate).toBe(false);
    expect(judgeLeaderMode({ text: '帮我续写下一段' }).delegate).toBe(false);
    expect(judgeLeaderMode({ text: '你好' }).delegate).toBe(false);
  });
});
